"""Recompute all Adam cases offline and compare with CPU PyTorch."""

from __future__ import annotations

import argparse
import gzip
import json
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
from pathlib import Path
from typing import Any

from erasemap.adam_study import SCHEMA, Adam, AdamStudy
from erasemap.continuation import ATOL
from erasemap.neural_state import SEEDS, distance
from experiments.run_continuation import BASE, compare, read_json

PROTOCOL = BASE / "adam-v1.json"
LOCK = "3f2d0eb50279d432d16aa1d2ce3bfa27b90053ed586281c75e479b3b16dedbc2"
ORACLE = BASE / "results" / "adam-torch-v1.json.gz"
FIELDS = ("weights", "first", "second")


def verify_one(row: dict[str, Any], ref: Adam, oracle: dict[str, Any]) -> dict[str, float]:
    keys = ("dataset", "owner", "shard", "seed", "labels", "correct", "before_changes")
    compare(
        {**{k: row[k] for k in keys}, "steps": ref.steps},
        {k: v for k, v in oracle.items() if k not in (*FIELDS, "probes")},
    )
    gaps = {}
    for k in FIELDS:
        vec = oracle[k]
        if not isinstance(vec, list) or any(type(x) is not float for x in vec):
            raise ValueError("Invalid reference array")
        gaps[k] = distance(getattr(ref, k), vec)
    if set(oracle["probes"]) != {"second", "both", "cancel", "counter"}:
        raise ValueError("Incomplete Adam controls")
    errors = []
    for name, probe in oracle["probes"].items():
        if not isinstance(probe, list) or any(type(x) is not float or x < 0 for x in probe):
            raise ValueError("Invalid reference probe")
        actual = row["cases"][name]["probes"]
        errors.append(distance(actual, probe))
        if [x > ATOL for x in actual] != [x > ATOL for x in probe]:
            raise ValueError("Inconsistent threshold")
    gaps["probes"] = max(errors)
    if max(gaps.values()) > ATOL or row["passed"] is not True:
        raise ValueError(f"Mismatch for {row['dataset']}, {row['seed']}, {row['owner']}")
    return gaps


def series(args: tuple[str, int, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    name, seed, oracle = args
    study = AdamStudy(name, seed)
    cases = []
    for owner, expected in zip(study.data.owners, oracle, strict=True):
        row, ref = study.run(owner)
        row["reference_gap"] = verify_one(row, ref, expected)
        # Prefix digests include floating point values and are local to one environment.
        row.pop("checkpoint_sha256")
        cases.append(row)
    return cases


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    counts = Counter(x["dataset"] for x in rows)
    if (
        counts != {"har": 60, "emg": 72}
        or len({(r["dataset"], r["seed"], r["owner"]) for r in rows}) != 132
    ):
        raise ValueError("Expected complete single-owner coverage")
    return dict(
        by_dataset=dict(counts),
        passed=sum(r["passed"] for r in rows),
        continuation_exact=sum(not any(r["continued_gap"].values()) for r in rows),
        stale_continuation_changed=sum(r["stale_continued_gap"]["weights"] > ATOL for r in rows),
        before_changed=sum(r["before_changes"] > 0 for r in rows),
        full_steps=sum(r["full_steps"] for r in rows),
        replay_steps=sum(r["replay_steps"] for r in rows),
        no_steps=sum(r["replay_steps"] == 0 for r in rows),
        accuracy_range={
            name: [
                op(r["correct"] / r["test_rows"] for r in rows if r["dataset"] == name)
                for op in (min, max)
            ]
            for name in counts
        },
        max_gap={k: max(r["reference_gap"][k] for r in rows) for k in (*FIELDS, "probes")},
        controls={
            name: {
                k: sum(r["cases"][name][k] for r in rows)
                for k in ("zero_detected", "pair_detected", "comparable", "exact")
            }
            for name in rows[0]["cases"]
        },
    )


def run(oracle: Path, workers: int) -> dict[str, Any]:
    spec = read_json(PROTOCOL)
    if (
        sha256(PROTOCOL.read_bytes()).hexdigest() != LOCK
        or sha256((BASE / "stream-v1.json").read_bytes()).hexdigest() != spec["protocol_sha256"]
    ):
        raise ValueError("Changed protocol")
    raw = gzip.decompress(oracle.read_bytes())

    def pairs(entries: list[tuple[str, Any]]) -> dict[str, Any]:
        obj = dict(entries)
        if len(entries) != len(obj):
            raise ValueError("Duplicate reference field")
        return obj

    truth = json.loads(raw, object_pairs_hook=pairs)
    if len(truth["cases"]) != 132 or not truth["torch"].startswith("2.12."):
        raise ValueError("Wrong PyTorch reference")
    tasks = [
        (d, s, [x for x in truth["cases"] if x["dataset"] == d and x["seed"] == s])
        for d in spec["datasets"]
        for s in SEEDS
    ]
    with ProcessPoolExecutor(workers) as pool:
        rows = [row for group in pool.map(series, tasks) for row in group]
    return dict(
        schema=SCHEMA, protocol=LOCK, torch=truth["torch"], summary=summarize(rows), cases=rows
    )


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--oracle", type=Path, default=ORACLE)
    p.add_argument("--workers", type=int, default=3, choices=range(1, 7))
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", type=Path)
    group.add_argument("--output", type=Path)
    args = p.parse_args()
    report = run(args.oracle, args.workers)
    if args.check:
        compare(report, read_json(args.check))
    else:
        with args.output.open("x", encoding="utf-8") as f:
            json.dump(report, f, allow_nan=False, separators=(",", ":"))
            f.write("\n")
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
