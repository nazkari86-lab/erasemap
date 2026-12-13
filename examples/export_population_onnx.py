"""Export and check the KAZ population demo's working and archived ONNX models."""

import argparse
import json
from hashlib import sha256
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import onnx
import onnxruntime as ort
from onnx import TensorProto, helper

from erasemap.live_derived_demo import model_comparison
from erasemap.live_recovery_demo import PopulationDemo, PopulationRecord
from erasemap.live_stores import load_stores

YEARS = np.arange(2020, 2025, dtype=np.float32).reshape(-1, 1)
TOLERANCE = {"atol": 1e-6, "rtol": 0.0}


def export_model(intercept: float, slope: float) -> bytes:
    constants = {"center": 2010.0, "scale": 10.0, "slope": slope, "intercept": intercept}
    graph = helper.make_graph(
        [
            helper.make_node("Sub", ["year", "center"], ["offset"]),
            helper.make_node("Div", ["offset", "scale"], ["x"]),
            helper.make_node("Mul", ["x", "slope"], ["trend"]),
            helper.make_node("Add", ["trend", "intercept"], ["growth_percent"]),
        ],
        "population_growth",
        [helper.make_tensor_value_info("year", TensorProto.FLOAT, ["N", 1])],
        [helper.make_tensor_value_info("growth_percent", TensorProto.FLOAT, ["N", 1])],
        [helper.make_tensor(k, TensorProto.FLOAT, [], [v]) for k, v in constants.items()],
    )
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 17)], ir_version=8)
    data = model.SerializeToString()
    onnx.checker.check_model(data, full_check=True)
    return data


def ridge(rows: list[PopulationRecord], exclude_kaz: bool) -> np.ndarray:
    """Solve the normal equations independently from consecutive raw population counts."""
    samples = [
        ((year - 2010) / 10, 100 * (value - previous) / previous)
        for (country, start, previous), (code, year, value) in pairwise(rows)
        if country == code and start + 1 == year <= 2019 and not (exclude_kaz and code == "KAZ")
    ]
    x, y = np.asarray(samples).T
    design = np.column_stack((np.ones_like(x), x))
    gram = design.T @ design + np.diag([0.0, 1.0])  # Only the slope is penalized.
    intercept, slope = np.linalg.solve(gram, design.T @ y)
    return intercept + slope * ((YEARS[:, 0].astype(np.float64) - 2010) / 10)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    root = args.dataset.resolve()
    with TemporaryDirectory(prefix="erasemap-onnx-") as folder:
        demo = PopulationDemo(root, load_stores(root / "stores.json"), Path(folder))
        before, after = demo.population_comparison("KAZ")
    comparison = model_comparison("KAZ", before, after)
    np.testing.assert_array_equal([t["year"] for t in comparison["target_test"]], YEARS[:, 0])

    models = {}
    files = {}
    for name, stage in (("working", "after"), ("archive", "before")):
        result = comparison[stage]
        data = export_model(**result["fit"])
        session = ort.InferenceSession(data, providers=["CPUExecutionProvider"])
        (output,) = session.run(None, {"year": YEARS})
        if output.dtype != np.float32 or output.shape != YEARS.shape:
            raise ValueError(f"Unexpected {name} output: {output.dtype} {output.shape}")
        predictions = output[:, 0]
        independent = ridge(before, exclude_kaz=name == "working")
        np.testing.assert_allclose(independent, result["predictions"], atol=1e-12, rtol=0)
        for expected in (independent, result["predictions"]):
            np.testing.assert_allclose(predictions, expected, **TOLERANCE)
        filename = f"{name}.onnx"
        files[filename] = data
        models[name] = {
            "file": filename,
            "sha256": sha256(data).hexdigest(),
            "training_rows": result["training_rows"],
            "target_training_rows": result["target_training_rows"],
            "predictions": predictions.tolist(),
            "project_predictions": result["predictions"],
            "numpy_predictions": independent.tolist(),
        }

    reference = {
        "subject": "KAZ",
        "population_sha256": demo.manifest["world_bank"],
        "input": "year",
        "output": "growth_percent",
        "inputs": YEARS.tolist(),
        "tolerance": TOLERANCE,
        "models": models,
    }
    files["reference.json"] = (json.dumps(reference, indent=2, allow_nan=False) + "\n").encode()
    args.output.mkdir(parents=True, exist_ok=True)
    for filename, data in files.items():
        (args.output / filename).write_bytes(data)


if __name__ == "__main__":
    main()
