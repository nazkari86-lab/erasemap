"""Rebuild cosine prototypes directly, without the ridge solver or matrix products."""

import argparse
import csv
import hashlib
import json
from collections import defaultdict
from pathlib import Path

import numpy as np

from scripts.audit_bank77 import REPORTS, require, source


def check(archive, report, folder):
    data = json.loads(report.read_bytes())
    require(source(folder) == json.loads((REPORTS / "source.json").read_bytes()), "Unexpected CSV")
    with np.load(archive, allow_pickle=False) as npz:
        values = npz["bank"]
    require(hashlib.sha256(values.tobytes()).hexdigest() == data["info"]["bank"]["sha256"], "Cache")
    with (folder / "train.csv").open(encoding="utf8") as f:
        names = [r["category"] for r in csv.DictReader(f)]
    queries = values[len(names) :].astype(np.int64)

    def rebuild(indexes):
        buckets = defaultdict(list)
        for i in indexes:
            buckets[names[i]].append(i)
        require(len(buckets) == 77, "Empty class")
        top = np.full(len(queries), -np.inf)
        best = np.full(len(queries), -1)
        for j, name in enumerate(sorted(buckets)):
            center = values[buckets[name]].sum(axis=0, dtype=np.int64)
            norm2 = int(np.sum(center * center))
            require(norm2 > 0, "Zero prototype")
            dots = np.einsum("ij,j->i", queries, center, dtype=np.int64)
            score = dots / np.sqrt(float(norm2))
            replace = score > top
            best[replace] = j
            top[replace] = score[replace]
        return best.tolist()

    original = list(range(len(names)))
    require(rebuild(original) == data["before"]["centroid"], "Before")
    for t in data["trials"]:
        gone = set(t["removed"])
        retained = [i for i in original if i not in gone]
        for state, keep in [
            ("now", retained),
            ("after", retained + t["continuation"]),
            ("stale", original + t["continuation"]),
        ]:
            require(rebuild(keep) == t[state]["centroid"], state)
    print("CSV + integer reductions agree with all 30,800 centroid predictions")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    for name in ("features", "report", "csv"):
        ap.add_argument(name, type=Path)
    args = ap.parse_args()
    check(args.features, args.report, args.csv)
