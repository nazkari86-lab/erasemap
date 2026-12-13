"""Regression cases for comparing the same prediction task on distinct versions."""

import json
from pathlib import Path
from typing import Any

import pytest

from erasemap import live_external_audit as audit
from erasemap.live_audit_panel import AuditPanel
from erasemap.live_stores import StoreError


def _model(path: Path) -> audit.ExternalAudit:
    endpoints = {
        stage: audit.ModelTarget("http://127.0.0.1:8123/" + stage, "")
        for stage in ("live", "restored")
    }
    return audit.ExternalAudit({}, "", "", endpoints, path)


def _write(path: Path, checked: int = 1) -> None:
    path.write_text(
        json.dumps(
            {
                "case": [
                    {
                        "name": "x",
                        "role": "subject",
                        "input": [checked],
                        "rule": "at_least",
                        "value": 2,
                    },
                    {"name": "ok", "role": "control", "input": [0], "rule": "at_least", "value": 1},
                ]
            }
        )
    )


def test_inputs_are_frozen_and_changed_answers_are_reported_even_below_threshold(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "tests.json"
    _write(path)
    inputs = []

    def predict(url: str, _header: str, _key: str, payload: dict[str, Any]) -> dict[str, Any]:
        inputs.append(payload["inputs"])
        _write(path, 5)
        return {"model_version": url, "predictions": [1.0 if url.endswith("live") else 1.5, 1.0]}

    monkeypatch.setattr(audit, "_service_json", predict)
    client = _model(path)
    report = client.compare("case", "model")
    assert inputs == [[[1], [0]], [[1], [0]]]
    assert report["model_output_changes"] == {
        "checked_count": 1,
        "changed_count": 1,
        "changed_tests": ["x"],
        "same_match_changed_value": ["x"],
    }
    assert report["assessment"] == {"status": "RETURN_NOT_DETECTED"}
    client.compare("case", "model")
    assert inputs[2:] == [[[5], [0]], [[5], [0]]]


def test_same_version_cannot_confirm_a_recovery(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "tests.json"
    _write(path)

    def predict(url: str, *_: object) -> dict[str, Any]:
        return {"model_version": "v1", "predictions": [0 if url.endswith("live") else 4, 1]}

    monkeypatch.setattr(audit, "_service_json", predict)
    panel = AuditPanel(_model(path))
    report = panel.compare("case", "model")
    assert report["assessment"] == {"status": "UNVERIFIED", "reason": "same_model_version"}
    assert report["returned"] is False and "model_output_changes" not in report
    panel.restore_target = audit.ModelTarget("http://127.0.0.1:8123/restore", "")
    with pytest.raises(StoreError, match="уже работает"):
        panel.restore_model("case", "v1")


def test_target_cannot_control_itself(tmp_path: Path) -> None:
    path = tmp_path / "tests.json"
    _write(path, 0)
    with pytest.raises(StoreError, match="другой вход"):
        _model(path).compare("case", "model")
    with pytest.raises(StoreError, match="другой вход"):
        AuditPanel(None).save_probes(
            {
                "subject": "case",
                "input_type": "scalar",
                "target": "1",
                "control": "1,0",
                "target_rule": "at_least",
                "target_value": "0.5",
                "control_rule": "at_most",
                "control_value": "1.5",
            }
        )
