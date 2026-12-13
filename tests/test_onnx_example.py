"""Check offline runtime assets without requiring any optional inference installation."""

import gzip
import json
from hashlib import sha256
from pathlib import Path

from scripts.verify_onnx_example import _predict

ASSETS = Path("src/erasemap/live_dashboard_assets")


def test_onnx_runtime_and_models_are_pinned() -> None:
    runtime = ASSETS / "ort"
    manifest = json.loads((runtime / "runtime.json").read_text())
    assert manifest["name"] == "onnxruntime-web@1.31.1"
    assert len(manifest["files"]) == 3
    for name, digest in manifest["files"].items():
        body = gzip.decompress((runtime / (name + ".gz")).read_bytes())
        assert sha256(body).hexdigest() == digest
        if name.endswith(".wasm"):
            assert body.startswith(b"\0asm")
    example = ASSETS / "population_onnx"
    reference = json.loads((example / "reference.json").read_text())
    assert reference["inputs"] == [[year] for year in range(2020, 2025)]
    for name in ("working", "archive"):
        model = reference["models"][name]
        assert sha256((example / model["file"]).read_bytes()).hexdigest() == model["sha256"]
        for value, projected in zip(model["predictions"], model["numpy_predictions"], strict=True):
            assert abs(value - projected) <= 1e-6


def test_threshold_sensitivity_and_strict_control_are_reproducible() -> None:
    models = json.loads((ASSETS / "population_onnx/reference.json").read_text())["models"]
    live, old = (models[key]["predictions"] for key in ("working", "archive"))
    assert live[0] > 0 and old[0] > 0
    pairs = list(zip(live[1:], old[1:], strict=True))
    assert all(a != b for a, b in pairs)
    assert [sum(b <= t < a for a, b in pairs) for t in [2.4, 2.45, 2.5]] == [2, 1, 0]


def test_recomputation_keeps_intercept_unpenalized() -> None:
    rows = [
        (code, year, 100, 102 if code == "KAZ" else 101)
        for year in range(2001, 2020)
        for code in ["KAZ", "KGZ", "TJK", "TKM", "UZB"]
    ]
    assert _predict(rows, working=True) == [1.0] * 5
    assert _predict(rows, working=False) == [1.2] * 5
