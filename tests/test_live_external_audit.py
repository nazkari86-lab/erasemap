from pathlib import Path
from typing import Any

import pytest

from erasemap import live_external_audit as audit
from erasemap.live_stores import StoreError


def test_qdrant_missing_mapping_is_unverified(monkeypatch: pytest.MonkeyPatch) -> None:
    requests: list[str] = []

    def service(url: str, *_: object) -> dict[str, Any]:
        requests.append(url)
        return {"status": "ok", "result": {"payload_schema": {}}}

    monkeypatch.setattr(audit, "_service_json", service)
    target = audit.QdrantTarget("http://127.0.0.1:6333", "working", "")
    restored = audit.QdrantTarget(target.base, "restored", "")
    check = audit.ExternalAudit(
        {"live": target, "restored": restored}, "owner", "keyword", {}, None
    )
    report = check.compare("sample", "qdrant")
    assert not report["returned"]
    for stage in ("live", "restored"):
        entry = report[stage]
        assert isinstance(entry, dict) and entry["status"] == "UNVERIFIED"
        assert "count" not in entry
    assert report["assessment"] == {"status": "UNVERIFIED", "reason": "working_unverified"}
    assert len(requests) == 2
    assert all("/points/" not in url for url in requests)


def test_model_control_failure_cannot_confirm_absence(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    requests: list[object] = []

    def service(url: str, header: str, key: str, payload: object) -> dict[str, Any]:
        requests.append(payload)
        return {
            "model_version": url,
            "predictions": [0.1, 0.4] if url.endswith("after") else [0.9, 0.7],
        }

    monkeypatch.setattr(audit, "_service_json", service)
    path = tmp_path / "probes.json"
    path.write_text("""
        {"example": [
          {"name":"target","role":"subject","input":[1],"rule":"at_least","value":0.7},
          {"name":"control","role":"control","input":[0],"rule":"at_least","value":0.5}
        ]}
        """)
    model = {
        "live": audit.ModelTarget("https://example.com/after", ""),
        "restored": audit.ModelTarget("https://example.com/restored", ""),
    }
    result = audit.ExternalAudit({}, "", "", model, path).compare("example", "model")
    live, restored = result["live"], result["restored"]
    assert isinstance(live, dict) and live["status"] == "UNVERIFIED"
    assert isinstance(restored, dict) and restored["status"] == "PRESENT"
    assert not result["returned"]
    assert requests == [{"inputs": [[1], [0]]}] * 2


@pytest.mark.parametrize("second_live", [0.1, 0.95])
def test_restore_rechecks_live_model_and_withholds_return_when_live_changes(
    monkeypatch: pytest.MonkeyPatch,
    second_live: float,
) -> None:
    from erasemap import live_audit_panel as panel_module

    service = "http://127.0.0.1:8002"
    working = "http://127.0.0.1:8001/predict"
    live_responses = iter([0.1, second_live])

    def request(
        url: str, header: str, key: str, payload: dict[str, Any], **_: Any
    ) -> dict[str, Any]:
        if url.endswith("/restore"):
            slot = payload["slot"]
            return {
                "predict_url": f"{service}/{slot}/predict",
                "model_version": "old",
                "slot": slot,
            }
        if url == working:
            return {"model_version": "current", "predictions": [next(live_responses), 0.8]}
        return {"model_version": "old", "predictions": [0.9, 0.8]}

    monkeypatch.setattr(audit, "_service_json", request)
    monkeypatch.setattr(panel_module, "_service_json", request)
    panel = panel_module.AuditPanel(None)
    panel.connect_model(
        {
            "live_url": working,
            "live_key": "",
            "copy_url": "",
            "copy_key": "",
            "restore_url": f"{service}/restore",
            "restore_key": "",
        }
    )
    panel.save_probes(
        {
            "subject": "example",
            "input_type": "numbers",
            "target": "1",
            "target_rule": "at_least",
            "target_value": "0.7",
            "control": "0",
            "control_rule": "at_least",
            "control_value": "0.5",
        }
    )
    report = panel.restore_model("example", "old")
    stable = second_live == 0.1
    assert report["live_stable"] is stable
    assert report["returned"] is stable
    assert report["assessment"] == (
        {"status": "RETURN_DETECTED"}
        if stable
        else {"status": "UNVERIFIED", "reason": "working_changed"}
    )
    assert report["live_before_restore"] != report["restored"]
    assert ("model_test_changes" in report) is stable


def test_failed_restored_control_withholds_return_even_when_probe_matches() -> None:
    live = {"status": "NOT_DETECTED", "controls_passed": 1, "controls_total": 1}
    restored = {"status": "PRESENT", "controls_passed": 0, "controls_total": 1}
    report = audit.ExternalAudit._report("example", "model", live, restored)
    assert report["restored"] == restored
    assert report["returned"] is False
    assert report["comparison_issue"] == "control_failed"
    assert report["assessment"] == {"status": "UNVERIFIED", "reason": "control_failed"}


@pytest.mark.parametrize("problem", ["no_control", "no_subject", "same_input", "duplicate_name"])
def test_invalid_in_memory_probes_cannot_confirm_return_or_absence(
    monkeypatch: pytest.MonkeyPatch, problem: str
) -> None:
    target = audit.panel_model_probe("target", "subject", "equals", "hit", "one", "text")
    control = audit.panel_model_probe("check", "control", "equals", "ok", "two", "text")
    if problem == "no_control":
        control["role"] = "subject"
    elif problem == "no_subject":
        target["role"] = "control"
    elif problem == "same_input":
        control["input"] = target["input"]
    else:
        control["name"] = target["name"]
    monkeypatch.setattr(audit, "_service_json", lambda *_: pytest.fail("invalid probes sent"))
    model = {stage: audit.ModelTarget(stage, "") for stage in ("live", "restored")}
    check = audit.ExternalAudit({}, "", "", model, None, {"example": [target, control]})
    report = check.compare("example", "model")
    assert report["returned"] is False
    assert report["assessment"] == {"status": "UNVERIFIED", "reason": "working_unverified"}
    assert "model_test_changes" not in report and "model_output_changes" not in report


@pytest.mark.parametrize(("rule", "threshold"), [("at_least", 2**53 + 1), ("at_most", 2**53 + 3)])
def test_integer_threshold_does_not_round_towards_a_false_match(
    rule: str, threshold: int
) -> None:
    probe = audit.panel_model_probe("p", "subject", rule, str(threshold), "one", "text")
    assert audit._matched(threshold, probe)
    assert not audit._matched(threshold - 1 if rule == "at_least" else threshold + 1, probe)


@pytest.mark.parametrize("controls_pass", [True, False])
def test_model_reports_returned_tests_alongside_existing_matches(
    monkeypatch: pytest.MonkeyPatch, controls_pass: bool
) -> None:
    def service(url: str, *_: object) -> dict[str, Any]:
        restored = url.endswith("/copy")
        return {
            "model_version": "old" if restored else "new",
            "predictions": [
                0.9,
                0.85 if restored else 0.2,
                0.5 if restored else 0.8,
                0.9 if controls_pass or not restored else 0.2,
            ],
        }

    def probe(name: str, role: str = "subject") -> dict[str, Any]:
        return {"name": name, "role": role, "rule": "at_least", "value": 0.7, "input": name}

    monkeypatch.setattr(audit, "_service_json", service)
    check = audit.ExternalAudit(
        {},
        "",
        "",
        {
            "live": audit.ModelTarget("https://example.com/live", ""),
            "restored": audit.ModelTarget("https://example.com/copy", ""),
        },
        None,
        {
            "subject": [
                probe("both"),
                probe("returned"),
                probe("live-only"),
                probe("check", "control"),
            ]
        },
    )
    report = check.compare("subject", "model")
    assert report["live"]["hits"] == report["restored"]["hits"] == 2  # type: ignore[index]
    assert report["returned"] is controls_pass
    if controls_pass:
        assert report["model_test_changes"] == {
            "in_both": ["both"],
            "restored_only": ["returned"],
            "live_only": ["live-only"],
        }
    else:
        assert report["comparison_issue"] == "control_failed"
        assert "model_test_changes" not in report


@pytest.mark.parametrize(
    ("working_ids", "restored_ids", "expected"),
    [
        (["1"], ["1", "2"], ["2"]),
        (["1"], ["1"], []),
        ([], ["1", "2"], ["1", "2"]),
        (["1", "3"], ["1", "2"], ["2"]),
    ],
)
def test_qdrant_detects_points_returned_after_partial_deletion(
    working_ids: list[str], restored_ids: list[str], expected: list[str]
) -> None:
    def stage(ids: list[str]) -> dict[str, object]:
        return {"status": "PRESENT" if ids else "NOT_DETECTED", "count": len(ids), "ids": ids}

    report = audit.ExternalAudit._report(
        "example", "qdrant", stage(working_ids), stage(restored_ids)
    )
    assert report["returned"] is bool(expected)
    assert report["reappeared_sample_ids"] == expected
    assert report["shared_count"] == len(set(working_ids) & set(restored_ids))
    assert report["live_only_sample_ids"] == [
        point for point in working_ids if point not in restored_ids
    ]
    assert report["assessment"] == {
        "status": "RETURN_DETECTED" if expected else "RETURN_NOT_DETECTED"
    }


@pytest.mark.parametrize("prefix", ["1", "2"])
def test_incomplete_qdrant_copy_preserves_proven_return_only(prefix: str) -> None:
    live = {"status": "PRESENT", "count": 1, "ids": ["1"]}
    copy = {"status": "PRESENT", "count": 3, "ids": [prefix]}
    report = audit.ExternalAudit._report("example", "qdrant", live, copy)
    assert report["returned_count"] == int(prefix == "2")
    assert report["assessment"] == {
        "status": "UNVERIFIED" if prefix == "1" else "PARTIAL_RETURN_DETECTED",
        "reason": "copy_inventory_partial",
    }


def test_qdrant_does_not_infer_return_from_truncated_live_sample() -> None:
    live = {"status": "PRESENT", "count": 21, "ids": [str(i) for i in range(20)]}
    copy = {"status": "PRESENT", "count": 1, "ids": ["20"]}
    report = audit.ExternalAudit._report("example", "qdrant", live, copy)
    assert report["returned"] is False
    assert "reappeared_sample_ids" not in report


@pytest.mark.parametrize("changed", [False, True])
def test_partial_live_inventory_preserves_only_observed_content_changes(changed: bool) -> None:
    selection = audit.ContentSelection(True, ())

    def stage(count: int, vectors: dict[str, int]) -> dict[str, object]:
        return {
            "status": "PRESENT",
            "count": count,
            "_point_ids": list(vectors),
            "_point_content": {
                key: selection.fingerprint({"vector": [value]}) for key, value in vectors.items()
            },
        }

    live = stage(3, {"1": 1, "2": 2})
    copy = stage(2, {"1": 5 if changed else 1, "3": 3})
    report = audit.ExternalAudit._report("example", "qdrant", live, copy, selection)
    assert report["returned"] is False and "returned_count" not in report
    assert report["assessment"] == {
        "status": "PARTIAL_CONTENT_CHANGED" if changed else "UNVERIFIED",
        "reason": "working_inventory_partial",
    }
    info = report["content_comparison"]
    assert isinstance(info, dict) and not info["complete"]
    assert info["checked_count"] == 1 and info["changed_count"] == int(changed)
    assert "_point_content" not in live and "_point_content" not in copy


def test_qdrant_reads_pages_and_finds_missing_id_after_preview(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(audit, "_QDRANT_PAGE_SIZE", 10)
    numbers = list(range(1, 28))

    def service(url: str, _header: str, _key: str, data: Any = None) -> dict[str, Any]:
        if "/points/" not in url:
            result: dict[str, Any] = {"payload_schema": {"owner": {"data_type": "keyword"}}}
        else:
            values = [n for n in numbers if "/copy/" in url or n != 24]
            if "/count" in url:
                result = {"count": len(values)}
            else:
                start = values.index(data["offset"]) if "offset" in data else 0
                end = start + data["limit"]
                result = {
                    "points": [
                        {"id": n, "payload": {"owner": "subject"}} for n in values[start:end]
                    ],
                    "next_page_offset": values[end] if end < len(values) else None,
                }
        return {"status": "ok", "result": result}

    monkeypatch.setattr(audit, "_service_json", service)
    origin = "http://127.0.0.1:6333"
    check = audit.ExternalAudit(
        {
            stage: audit.QdrantTarget(origin, name, "")
            for stage, name in [("live", "working"), ("restored", "copy")]
        },
        "owner",
        "keyword",
        {},
        None,
    )
    report = check.compare("subject", "qdrant")
    assert report["returned_count"] == 1
    assert report["reappeared_sample_ids"] == ["24"]
    live = report["live"]
    assert isinstance(live, dict)
    assert len(live["ids"]) == 20 and live["ids_checked"] == 26
    assert "_point_ids" not in live


@pytest.mark.parametrize(
    ("cursor", "limit"),
    [(False, 1), (-1, 1), (2**64, 1), ("", 1), (" ", 1), (1, 2), (2, 2)],
)
def test_inconsistent_scroll_cannot_prove_a_return(
    monkeypatch: pytest.MonkeyPatch, cursor: object, limit: int
) -> None:
    monkeypatch.setattr(audit, "_QDRANT_PAGE_SIZE", 1)
    # At the cap we can check the cursor type. Otherwise the next page must start there.
    monkeypatch.setattr(audit, "_QDRANT_READ_LIMIT", limit)

    def query(target: audit.QdrantTarget, operation: str = "", **body: Any) -> dict[str, Any]:
        if not operation:
            return {"payload_schema": {"owner": {"data_type": "keyword"}}}
        copy = target.collection == "restored"
        if "/count" in operation:
            return {"count": 2 if copy else 0}
        if not copy:
            return {"points": []}
        first = "offset" not in body
        return {
            "points": [{"id": 1 if first else 3, "payload": {"owner": "example"}}],
            "next_page_offset": cursor if first else None,
        }

    monkeypatch.setattr(audit.QdrantTarget, "query", query)
    targets = {stage: audit.QdrantTarget("mock", stage, "") for stage in ("live", "restored")}
    check = audit.ExternalAudit(targets, "owner", "keyword", {}, None)
    report = check.compare("example", "qdrant")
    assert report["assessment"] == {"status": "UNVERIFIED", "reason": "copy_unverified"}
    assert report["returned"] is False and "returned_count" not in report


def test_qdrant_rejects_duplicate_points_across_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    from erasemap.live_stores import StoreError

    monkeypatch.setattr(audit, "_QDRANT_PAGE_SIZE", 1)
    monkeypatch.setattr(
        audit.QdrantTarget,
        "query",
        lambda *args, **kwargs: {
            "points": [{"id": 1}],
            "next_page_offset": 2,
        },
    )
    target = audit.QdrantTarget("http://127.0.0.1:6333", "working", "")
    with pytest.raises(StoreError, match="страницы Qdrant"):
        audit._qdrant_point_ids(target, {}, 2)


def test_qdrant_caps_internal_pages_and_marks_restore_comparison_incomplete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(audit, "_QDRANT_PAGE_SIZE", 2)
    monkeypatch.setattr(audit, "_QDRANT_READ_LIMIT", 3)
    seen = []

    def page(_target: audit.QdrantTarget, operation: str, **body: Any) -> dict[str, Any]:
        seen.append(body["limit"])
        start = body.get("offset", 1)
        stop = start + body["limit"]
        return {"points": [{"id": n} for n in range(start, stop)], "next_page_offset": stop}

    monkeypatch.setattr(audit.QdrantTarget, "query", page)
    target = audit.QdrantTarget("http://127.0.0.1:6333", "working", "")
    ids = audit._qdrant_point_ids(target, {}, 9)
    assert ids == ["1", "2", "3"] and seen == [2, 1]
    live = {"status": "PRESENT", "count": 9, "_point_ids": ids}
    restored = {"status": "PRESENT", "count": 1, "_point_ids": ["9"]}
    report = audit.ExternalAudit._report("subject", "qdrant", live, restored)
    assert report["comparison_complete"] is False
    assert report["comparison_issue"] == "live_inventory_truncated"
    assert report["returned"] is False
    assert "returned_count" not in report
    assert report["assessment"] == {
        "status": "UNVERIFIED",
        "reason": "working_inventory_partial",
    }


def test_scalar_input_preserves_integer_for_checkpoint_and_accepts_decimal() -> None:
    def convert(text: str) -> Any:
        return audit.panel_model_probe(
            "demo", "subject", "at_least", "1", text, "scalar"
        )["input"]

    assert type(convert("2024")) is int and convert("2024") == 2024
    assert convert("1,25") == 1.25
    for invalid in ("NaN", "Inf", "1e999", "1,2,3", " "):
        with pytest.raises(ValueError):
            convert(invalid)


def test_bad_control_prevents_restore_even_when_live_has_matches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from erasemap.live_audit_panel import AuditPanel

    panel = AuditPanel(None)
    panel.restore_target = audit.ModelTarget("http://127.0.0.1:8002/restore", "")
    monkeypatch.setattr(
        audit.ExternalAudit,
        "observe",
        lambda *_: {"status": "PRESENT", "controls_passed": 0, "controls_total": 1},
    )
    with pytest.raises(StoreError, match="контрольный тест"):
        panel.restore_model("test", "old")
