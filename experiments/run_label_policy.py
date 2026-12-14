"""Enumerate every permitted clean and stale continuation on the selected cases."""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
from pathlib import Path
from typing import Any

from erasemap.adam_study import AdamStudy
from erasemap.label_policy import BUDGETS, analyze, policy_trial
from erasemap.neural_state import SEEDS
from experiments.run_continuation import BASE, compare, read_json
from experiments.run_labels import LOCK as ORIGIN
from experiments.run_labels import ORACLE, read_gzip, verify_one

PROTOCOL = BASE / "labels-policy-v1.json"
LOCK = "b8838272a49d15e1978f4e2d9b6f0f7036e31134fa2c9e46bd94cfaef9bd307c"


def series(args: tuple[str, int, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    name, seed, rows = args
    study = AdamStudy(name, seed)
    compare(list(study.data.owners), [r["owner"] for r in rows])
    return [policy_trial(study, row) for row in rows]


def count(rows: list[dict[str, Any]], budget: int) -> dict[str, int]:
    obs = [analyze(x, budget) for x in rows]
    fields = (
        "allowed",
        "unique",
        "nominal_false_alarms",
        "stale_vs_nominal",
        "stale_outside",
        "stale_guaranteed_one_error",
        "primary_outside",
        "second_outside",
    )
    return dict(
        budget=budget,
        cases=len(rows),
        all_stale_outside=sum(r["closest"] > 0 for r in obs),
        **{k: sum(int(x[k]) for x in obs) for k in fields},
    )


def run(workers: int) -> dict[str, Any]:
    spec = read_json(PROTOCOL)
    labels = read_json(BASE / "results/labels-v1.json")
    if (
        sha256(PROTOCOL.read_bytes()).hexdigest() != LOCK
        or labels["protocol"] != ORIGIN
        or spec["source"] != ORIGIN
        or len(labels["cases"]) != 132
    ):
        raise ValueError("Changed protocol")
    cases = labels["cases"]
    for row, oracle in zip(cases, read_gzip(ORACLE)["cases"], strict=True):
        verify_one(row, oracle)
    jobs = [
        (name, seed, [x for x in cases if x["dataset"] == name and x["seed"] == seed])
        for name in ("emg", "har")
        for seed in SEEDS
    ]
    with ProcessPoolExecutor(workers) as pool:
        rows = [r for group in pool.map(series, jobs) for r in group]
    if len(rows) != 132:
        raise ValueError("Incomplete coverage")
    summary = {
        name: [count([x for x in rows if name in ("all", x["dataset"])], b) for b in BUDGETS]
        for name in ("all", "har", "emg")
    }
    return dict(schema=spec["schema"], protocol=LOCK, summary=summary, cases=rows)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--workers", type=int, choices=range(1, 7), default=3)
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--output", type=Path)
    group.add_argument("--check", type=Path)
    args = p.parse_args()
    report = run(args.workers)
    if args.check:
        compare(report, read_json(args.check))
    else:
        with args.output.open("x", encoding="utf-8") as f:
            json.dump(report, f, allow_nan=False, separators=(",", ":"))
            f.write("\n")
    print(json.dumps(report["summary"], indent=2))


if __name__ == "__main__":
    main()
