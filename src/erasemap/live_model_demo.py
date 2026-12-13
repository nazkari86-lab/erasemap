"""Exercise a persisted model restore through the same HTTP contract as external deployments."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from typing import Any

from erasemap.live_audit_panel import AuditPanel
from erasemap.live_derived_demo import _predictor, model_comparison
from erasemap.live_recovery_demo import PopulationDemo
from erasemap.live_stores import StoreError


def _artifact(fit: dict[str, float]) -> tuple[str, bytes]:
    encoded = json.dumps(fit, sort_keys=True, allow_nan=False).encode()
    return "ridge-" + sha256(encoded).hexdigest(), encoded


@contextmanager
def _deployment(working_version: str, working: dict[str, float], checkpoint: Path) -> Iterator[str]:
    slots: dict[str, tuple[str, dict[str, float]]] = {}

    class Handler(BaseHTTPRequestHandler):
        timeout = 5

        def log_message(self, format: str, *args: object) -> None:
            pass

        def do_POST(self) -> None:
            try:
                size = int(self.headers["Content-Length"])
                if not 0 < size <= 4096:
                    raise ValueError
                payload = json.loads(self.rfile.read(size))
                if self.path == "/restore":
                    result = self.restore(payload)
                else:
                    result = self.predict(payload)
            except (KeyError, OSError, TypeError, ValueError):
                self.send_error(400)
                return
            response = json.dumps(result, allow_nan=False).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(response)))
            self.end_headers()
            self.wfile.write(response)

        def restore(self, payload: dict[str, Any]) -> dict[str, str]:
            slot = payload["slot"]
            if (
                payload["checkpoint"] != checkpoint.stem
                or not re.fullmatch(r"erasemap-restore-[a-f0-9]{32}", slot)
                or slot in slots
            ):
                raise ValueError
            raw = checkpoint.read_bytes()
            if checkpoint.stem != "ridge-" + sha256(raw).hexdigest():
                raise ValueError
            slots[slot] = (checkpoint.stem, json.loads(raw))
            return {
                "slot": slot,
                "model_version": checkpoint.stem,
                "predict_url": f"{origin}/copies/{slot}/predict",
            }

        def predict(self, payload: dict[str, Any]) -> dict[str, Any]:
            years = payload["inputs"]
            if (
                not isinstance(years, list)
                or not 1 <= len(years) <= 20
                or any(type(year) is not int or not 2000 <= year <= 2024 for year in years)
            ):
                raise ValueError
            if self.path == "/predict":
                version, fit = working_version, working
            else:
                match = re.fullmatch(r"/copies/([^/]+)/predict", self.path)
                if not match:
                    raise ValueError
                version, fit = slots[match[1]]
            return {
                "model_version": version,
                "predictions": [
                    fit["intercept"] + fit["slope"] * _predictor(year) for year in years
                ],
            }

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        origin = f"http://127.0.0.1:{server.server_port}"
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        try:
            yield origin
        finally:
            server.shutdown()
            thread.join()


def model_checkpoint_demo(demo: PopulationDemo, subject: str) -> dict[str, object]:
    before, after = demo.population_comparison(subject)
    comparison = model_comparison(subject, before, after)
    original, retrained = comparison["before"], comparison["after"]
    rows = comparison["target_test"]
    year, control_year = rows[-1]["year"], rows[0]["year"]
    old_score, live_score = original["predictions"][-1], retrained["predictions"][-1]
    lower = min(original["predictions"][0], retrained["predictions"][0]) - 0.01
    upper = max(original["predictions"][0], retrained["predictions"][0]) + 0.01
    if old_score == live_score:
        raise StoreError("Прогнозы совпадают для выбранного года.")
    probes = [
        {
            "name": f"Прогноз за {year} год",
            "role": "subject",
            "input": year,
            "rule": "at_least" if old_score > live_score else "at_most",
            "value": (old_score + live_score) / 2,
        },
        {
            "name": f"Нижняя граница прогноза за {control_year} год",
            "role": "control",
            "input": control_year,
            "rule": "at_least",
            "value": lower,
        },
        {
            "name": f"Верхняя граница прогноза за {control_year} год",
            "role": "control",
            "input": control_year,
            "rule": "at_most",
            "value": upper,
        },
    ]
    old_version, old_bytes = _artifact(original["fit"])
    working_version, _ = _artifact(retrained["fit"])
    with TemporaryDirectory(prefix="model-checkpoint-", dir=demo.root) as tmp:
        checkpoint = Path(tmp) / f"{old_version}.json"
        checkpoint.write_bytes(old_bytes)
        with _deployment(working_version, retrained["fit"], checkpoint) as url:
            panel = AuditPanel(None)
            panel.connect_model(
                {
                    "live_url": f"{url}/predict",
                    "live_key": "",
                    "copy_url": "",
                    "copy_key": "",
                    "restore_url": f"{url}/restore",
                    "restore_key": "",
                }
            )
            panel.audit = replace(panel.audit, panel_probes={subject: probes})
            report = panel.restore_model(subject, old_version)
    return {
        **report,
        "scope": "public_population_ridge_checkpoint",
        "threshold_design": "midpoint selected from this pair of forecasts",
        "checkpoint_sha256": old_version.removeprefix("ridge-"),
        "test_year": year,
    }
