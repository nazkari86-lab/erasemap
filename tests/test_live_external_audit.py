from pathlib import Path
from typing import Any

import pytest

from erasemap import live_external_audit as audit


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
    assert report["live_before_restore"] != report["restored"]


def test_failed_restored_control_withholds_return_even_when_probe_matches() -> None:
    live = {"status": "NOT_DETECTED", "controls_passed": 1, "controls_total": 1}
    restored = {"status": "PRESENT", "controls_passed": 0, "controls_total": 1}
    report = audit.ExternalAudit._report("example", "model", live, restored)
    assert report["restored"] == restored
    assert report["returned"] is False
    assert report["comparison_issue"] == "control_failed"


@pytest.mark.parametrize(
    ("working_ids", "restored_ids", "expected"),
    [(["1"], ["1", "2"], ["2"]), (["1"], ["1"], []), ([], ["1", "2"], ["1", "2"])],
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


def test_qdrant_does_not_infer_return_from_truncated_live_sample() -> None:
    live = {"status": "PRESENT", "count": 21, "ids": [str(i) for i in range(20)]}
    copy = {"status": "PRESENT", "count": 1, "ids": ["20"]}
    report = audit.ExternalAudit._report("example", "qdrant", live, copy)
    assert report["returned"] is False
    assert "reappeared_sample_ids" not in report
