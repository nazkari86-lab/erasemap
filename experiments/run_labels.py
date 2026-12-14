"""Recompute held-out and interpolation checks against separate PyTorch predictions."""

from __future__ import annotations

import argparse
import gzip
import json
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
from pathlib import Path
from typing import Any

from erasemap.adam_study import AdamStudy
from erasemap.label_study import BUDGETS, DEPTHS, SCHEMA, SELECTION_SEED, outcome, trial
from erasemap.neural_state import SEEDS
from experiments.run_continuation import BASE, compare, read_json

LOCK = "89638f4d8e859046528eb72570afeb26a11e5ba6cf8dc11aa7c1a1894ddb1714"
NOTE = "819892cbf2820e804749673d0102190ccaa71f8b45cc54fbb7b0f41f6a4bd0c4"
ORACLE = BASE / "results/labels-torch-v1.json.gz"


def verify_one(actual: dict[str, Any], expected: dict[str, Any]) -> None:
    keys = ("dataset", "owner", "seed", "shard", "changes", "margin", "pairs", "labels")
    digests = actual["digests"]
    if (
        digests["pre"] != digests["pre_stale"]
        or digests["reference"] != digests["replay"]
        or not actual["weight_gap"] > 0
        or actual["replay_checks"] != 160
    ):
        raise ValueError("Control failed")
    compare(
        {
            **{k: actual[k] for k in keys},
            "digests": {k: digests[k] for k in ("pre", "reference", "stale", "other")},
        },
        expected,
    )


def series(job: tuple[str, int, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    name, seed, refs = job
    study = AdamStudy(name, seed)
    rows = []
    for owner, ref in zip(study.data.owners, refs, strict=True):
        row = trial(study, owner)
        verify_one(row, ref)
        rows.append(row)
    return rows


def summary(rows: list[dict[str, Any]], arm: str) -> dict[str, Any]:
    def rates(b: int) -> dict[str, Any]:
        v = [outcome(r, 12, b, arm) for r in rows]
        return dict(
            budget=b,
            expected_uniform=sum(x["uniform"] for x in v),
            random=sum(x["random"] > 0 for x in v),
            margin=sum(x["margin"] > 0 for x in v),
            by_depth=[sum(outcome(r, d, b, arm)["differences"] > 0 for r in rows) for d in DEPTHS],
        )

    hits = [r for r in rows if outcome(r, 12, 16, arm)["differences"]]
    return dict(
        cases=len(rows),
        full_pool=sum(bool(r["changes"][arm]) for r in rows),
        main=len(hits),
        missed_by_full_pool=sum(not r["changes"][arm] for r in hits),
        budgets=[rates(b) for b in BUDGETS],
    )


def read_gzip(path: Path) -> dict[str, Any]:
    def unique(entries: list[tuple[str, Any]]) -> dict[str, Any]:
        if len(dict(entries)) != len(entries):
            raise ValueError("Duplicate key")
        return dict(entries)

    tree = json.loads(gzip.decompress(path.read_bytes()), object_pairs_hook=unique)
    if not isinstance(tree, dict):
        raise ValueError("Expected an object")
    return tree


def run(oracle: Path, workers: int) -> dict[str, Any]:
    plan = BASE / "labels-v1.json"
    spec = read_json(plan)
    if (
        sha256(plan.read_bytes()).hexdigest() != LOCK
        or sha256((BASE / "labels-clarification-v1.txt").read_bytes()).hexdigest() != NOTE
        or sha256((BASE / "adam-v1.json").read_bytes()).hexdigest() != spec["adam_protocol"]
        or sha256((BASE / "stream-v1.json").read_bytes()).hexdigest()
        != read_json(BASE / "adam-v1.json")["protocol_sha256"]
        or spec["depths"] != list(DEPTHS)
        or spec["budgets"] != list(BUDGETS)
        or spec["seed"] != SELECTION_SEED
    ):
        raise ValueError("Protocol mismatch")
    truth = read_gzip(oracle)
    cases = truth["cases"]
    if (
        set(truth) != {"protocol", "torch", "cases"}
        or truth["protocol"] != LOCK
        or truth["torch"] != "2.12.0"
        or len(cases) != 132
    ):
        raise ValueError("Unexpected reference")
    tasks = [
        (key, seed, [row for row in cases if row["dataset"] == key and row["seed"] == seed])
        for key in ("emg", "har")
        for seed in SEEDS
    ]
    with ProcessPoolExecutor(workers) as pool:
        rows = [row for group in pool.map(series, tasks) for row in group]
    if len(rows) != 132 or len({(r["dataset"], r["seed"], r["owner"]) for r in rows}) != 132:
        raise ValueError("Missing case")
    hist = {
        name: {
            arm: summary([r for r in rows if name in ("all", r["dataset"])], arm)
            for arm in ("stale", "other")
        }
        for name in ("all", "emg", "har")
    }
    return dict(
        schema=SCHEMA,
        protocol=LOCK,
        note=NOTE,
        torch=truth["torch"],
        depths=list(DEPTHS),
        summary=hist,
        cases=rows,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--oracle", type=Path, default=ORACLE)
    parser.add_argument("--workers", type=int, choices=range(1, 7), default=3)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--output", type=Path)
    group.add_argument("--check", type=Path)
    args = parser.parse_args()
    report = run(args.oracle, args.workers)
    if args.check:
        compare(report, read_json(args.check))
    else:
        with args.output.open("x", encoding="utf-8") as stream:
            json.dump(report, stream, allow_nan=False, separators=(",", ":"))
            stream.write("\n")
    print(json.dumps(report["summary"], indent=2))


if __name__ == "__main__":
    main()
