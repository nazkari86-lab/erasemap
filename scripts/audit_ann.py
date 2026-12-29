"""Standalone external neighbor audit. This reader never imports EraSeMap."""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

import h5py
import numpy as np

DATA = "7f24e5122b71346346686a6ea80e08d9145b9c020f9f2db4c4c799dfcfc96a07"
PREDICTIONS = "daa51cfe0f112493b7f76f8c26935248864d97ee64cdbaab7f4b5483f9fa4a54"


def audit(source, forecast):
    with source.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != DATA:
            raise ValueError("Changed benchmark")
    raw = forecast.read_bytes()
    if hashlib.sha256(raw).hexdigest() != PREDICTIONS:
        raise ValueError("Changed predictions")
    rows = json.loads(raw)
    with h5py.File(source, "r") as dataset:
        x = dataset["train"][:].astype(np.int32)
        q = dataset["test"][:].astype(np.int32)
        neighbors = dataset["neighbors"][:]
        distances = dataset["distances"][:]
    if neighbors.shape != (10000, 100) or len(rows) != 10000:
        raise ValueError("Not all queries present")
    result = Counter()
    differences = []
    for i, (pred, ids) in enumerate(zip(rows, neighbors.tolist(), strict=True)):
        if len(set(ids)) < 100 or min(ids) < 0 or max(ids) >= len(x):
            raise ValueError("Invalid reference IDs")
        if len(pred) != 10 or len({j for _, j in pred}) != 10:
            raise ValueError("Non-unique output")
        result["queries"] += 1
        result["deleted_returned"] += sum(j % 10 == 0 for _, j in pred)
        # Independently measure squared distance from coordinates for each published ID.
        measured = np.sum((x[ids] - q[i]) ** 2, axis=1, dtype=np.int64)
        if not np.allclose(np.sqrt(measured), distances[i], rtol=1e-6, atol=1e-4):
            raise ValueError(f"Invalid reference distances at {i}")
        supplied = [[d, j] for d, j in zip(measured.tolist(), ids, strict=True) if j % 10]
        top = sorted(supplied)[:10]
        result["raw_order"] += int(supplied[:10] == pred)
        result["raw_set"] += int(sorted(supplied[:10]) == sorted(pred))
        valid = len(top) == 10 and measured[-1] > top[-1][0]
        result["incomplete_reference"] += int(not valid)
        result["ordered_with_ties_resolved"] += int(valid and pred == top)
        result["distance_inversions"] += int(bool(np.any(np.diff(measured) < 0)))
        if pred != supplied[:10] or not valid:
            differences.append(i)
    return {**result, "raw_discrepancies_or_unresolved": differences}


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("input", type=Path)
    cli.add_argument("predictions", type=Path)
    args = cli.parse_args()
    print(json.dumps(audit(args.input, args.predictions), indent=2))
