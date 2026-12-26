from __future__ import annotations

import json
from typing import Any

import pytest

from erasemap import live_external_audit as audit
from erasemap.live_audit_panel import AuditPanel
from erasemap.live_stores import StoreError
from erasemap.qdrant_content import ContentSelection


def _point(key: int, label: object, vector: object) -> dict[str, Any]:
    return {"id": key, "payload": {"label": label, "hidden": "private-other"}, "vector": vector}


def _service(
    monkeypatch: pytest.MonkeyPatch,
    working: list[dict[str, Any]],
    copy: list[dict[str, Any]],
    *,
    vectors: bool = True,
    fields: str = "label",
) -> AuditPanel:
    def query(target: audit.QdrantTarget, operation: str = "", **body: Any) -> dict[str, Any]:
        points = working if target.collection == "live" else copy
        if not operation:
            return {"payload_schema": {"owner": {"data_type": "keyword"}}}
        assert body["filter"] == {"must": [{"key": "owner", "match": {"value": "user"}}]}
        if "/count" in operation:
            return {"count": len(points)}
        assert body["with_vector"] is vectors
        assert body["with_payload"] == [*(fields.split(",") if fields else []), "owner"]
        size = body["limit"]
        if size > 2:
            raise audit._LargeResponse("test page cap")
        start = body.get("offset", 0)
        end = start + size
        return {
            "points": [
                {**p, "payload": {"owner": "user", **p.get("payload", {})}}
                for p in points[start:end]
            ],
            "next_page_offset": end if end < len(points) else None,
        }

    monkeypatch.setattr(audit.QdrantTarget, "query", query)
    panel = AuditPanel(None)
    settings = {
        "url": "http://127.0.0.1:6333",
        "key": "private-key",
        "collection": "live",
        "field": "owner",
        "subject_type": "keyword",
        "restored": "copy",
    }
    if fields or vectors:
        settings.update(vectors="yes" if vectors else "no", fields=fields)
    panel.connect_qdrant(settings)
    return panel


def test_changed_content_is_distinct_from_new_points_and_never_exported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    working = [_point(i, "private-x", [0.875, 0.123]) for i in range(5)]
    copy = working.copy()
    copy[1] = _point(1, "private-y", [0.25, 0.75])
    copy[4] = _point(4, "private-z", [0.875, 0.123])
    panel = _service(monkeypatch, working, copy)
    report = panel.compare("user", "qdrant")
    assert report["returned"] is False and report["returned_count"] == 0
    assert report["assessment"] == {"status": "CONTENT_CHANGED"}
    info = report["content_comparison"]
    assert isinstance(info, dict)
    assert info["checked_count"] == 5 and info["changed_count"] == 2
    assert info["vector_changed_count"] == 1 and info["fields"] == {"label": 2}
    assert info["samples"][0] == {"id": "1", "vector": True, "fields": ["label"]}
    assert info["sample_ids"] == ["1", "4"]
    encoded = json.dumps(report)
    assert all(token not in encoded for token in ("private-", "_point_", "0.875", "0.75"))
    copy.append(_point(6, "private-new", [1, 2]))
    report = panel.compare("user", "qdrant")
    assert report["assessment"] == {"status": "RETURN_DETECTED"}
    assert report["content_comparison"] == info
    assert report["reappeared_sample_ids"] == ["6"]
    from erasemap.overview import overview

    result = overview((), panel, "user", panel.revision)
    assert result["issues"] == ["LIVE_SIGNAL", "COPY_SIGNAL", "CHANGED"]
    assert result["observations"][0]["changed"] == 2
    assert "private-" not in json.dumps(result)


def test_live_edits_during_restore_invalidate_comparison(monkeypatch: pytest.MonkeyPatch) -> None:
    working = [_point(1, "private-live", [1, 2])]
    panel = _service(monkeypatch, working, [*working, _point(2, "private-old", [1, 2])])
    before = panel.audit.observe("user", "qdrant", "live")
    working[0] = _point(1, "private-edited", [1, 2])
    report = panel._verify_recovery("user", "qdrant", before)
    assert report["live_stable"] is False
    assert report["assessment"] == {"status": "UNVERIFIED", "reason": "working_changed"}
    assert "content_comparison" not in report and "returned_count" not in report
    assert "private-" not in json.dumps(report)


def test_field_selection_null_absence_and_misspelling(monkeypatch: pytest.MonkeyPatch) -> None:
    point = _point(1, None, [1, 2])
    copy = [_point(1, None, [2, 1])]
    panel = _service(monkeypatch, [point], copy, vectors=False)
    assert panel.compare("user", "qdrant")["assessment"] == {"status": "RETURN_NOT_DETECTED"}
    del copy[0]["payload"]["label"]
    assert panel.compare("user", "qdrant")["assessment"] == {"status": "CONTENT_CHANGED"}
    del point["payload"]["label"]
    assert panel.compare("user", "qdrant")["assessment"] == {
        "status": "UNVERIFIED",
        "reason": "content_fields_missing",
    }
    panel = _service(monkeypatch, [point], copy, vectors=False, fields="")
    report = panel.compare("user", "qdrant")
    assert "content_comparison" not in report and "content_requested" not in report
    assert report["assessment"] == {"status": "RETURN_NOT_DETECTED"}


def test_selected_vector_only_and_incomplete_copy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(audit, "_QDRANT_READ_LIMIT", 1)
    panel = _service(
        monkeypatch,
        [_point(1, "a", [1, 2])],
        [_point(1, "a", [2, 1]), _point(2, "a", [3, 4])],
        fields="",
    )
    report = panel.compare("user", "qdrant")
    assert report["assessment"] == {
        "status": "PARTIAL_CONTENT_CHANGED",
        "reason": "copy_inventory_partial",
    }
    assert report["returned"] is False
    info = report["content_comparison"]
    assert isinstance(info, dict) and info["changed_count"] == 1 and not info["complete"]


def test_named_sparse_and_multivectors_are_checked_by_value() -> None:
    selected = ContentSelection(True, ("label",))
    a = {"dense": [[1, 2], [3, 4]], "sparse": {"values": [0.25], "indices": [5]}}
    b = {"sparse": {"indices": [5], "values": [0.25]}, "dense": [[1, 2], [3, 4]]}
    assert selected.fingerprint(_point(1, {"a": 1, "b": 2}, a)) == selected.fingerprint(
        _point(1, {"b": 2, "a": 1}, b)
    )
    for bad in [None, [], {}, [True], [float("inf")], [[1], [2, 3]], {"v": {"indices": [1]}}]:
        with pytest.raises(StoreError):
            selected.fingerprint(_point(1, "a", bad))


def test_invalid_or_overbroad_selection_is_rejected() -> None:
    for fields in [(), ("a", "a"), ("",), ("a.b",), ("*",), tuple(str(i) for i in range(13))]:
        with pytest.raises(StoreError):
            ContentSelection(False, fields)


def test_missing_vectors_cannot_be_interpreted_as_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    point = _point(1, "a", [1, 0])
    panel = _service(monkeypatch, [point], [{"id": 1, "payload": {"label": "a"}}])
    report = panel.compare("user", "qdrant")
    assert report["assessment"] == {"status": "UNVERIFIED", "reason": "copy_unverified"}
    assert "content_comparison" not in report
    assert "_point_content" not in json.dumps(report)


def test_no_shared_ids_do_not_produce_field_or_vector_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    panel = _service(
        monkeypatch, [_point(8, "a", [0, 1])], [_point(9, "b", [1, 0])]
    )
    report = panel.compare("user", "qdrant")
    assert report["assessment"] == {"status": "RETURN_DETECTED"}
    assert report["reappeared_sample_ids"] == ["9"]
    assert report["live_only_sample_ids"] == ["8"]
    info = report["content_comparison"]
    assert isinstance(info, dict) and info["complete"]
    assert info["checked_count"] == info["changed_count"] == 0


def test_shared_samples_are_bounded_even_when_every_point_changed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    panel = _service(
        monkeypatch,
        [_point(i, "a", [1, 0]) for i in range(24)],
        [_point(i, "b", [1, 0]) for i in range(24)],
    )
    report = panel.compare("user", "qdrant")
    info = report["content_comparison"]
    assert isinstance(info, dict) and info["complete"]
    assert info["changed_count"] == info["checked_count"] == 24
    assert len(info["samples"]) == len(info["sample_ids"]) == 20
    assert report["returned_count"] == 0
