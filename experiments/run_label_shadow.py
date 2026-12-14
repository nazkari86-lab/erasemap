"""Compare selectors at identical candidate budgets on an allowed multi-model bank."""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
from pathlib import Path
from typing import Any

from erasemap.adam_study import AdamStudy
from erasemap.label_policy import BUDGETS
from erasemap.label_shadow import evaluate
from erasemap.neural_state import SEEDS
from experiments.run_continuation import BASE, compare, read_json
from experiments.run_label_design import LOCK as SOURCE

LOCK = "25417dd150c6fecd0b62badd90d601f62fa5251804215e47c46c1a1a482adc84"
PROTOCOL = BASE / "labels-shadow-v1.json"


def batch(
    job: tuple[str, int, list[tuple[dict[str, Any], dict[str, Any]]]],
) -> list[dict[str, Any]]:
    name, seed, items = job
    study = AdamStudy(name, seed)
    compare(list(study.data.owners), [r["owner"] for r, _ in items])
    return [evaluate(study, row, ref) for row, ref in items]


def summary(rows: list[dict[str, Any]], b: int) -> dict[str, Any]:
    scores = [r["results"][str(b)] for r in rows]
    methods = {}
    for name in scores[0]:
        pairs = [
            (x > 0, y > 0)
            for r in scores
            for x, y in zip(r[name]["minimum"], r["round_robin"]["minimum"], strict=True)
        ]
        methods[name] = dict(
            **{
                key: sum(r[name][key] for r in scores)
                for key in ("objective", "unique", "outside", "robust")
            },
            wins=sum(x > y for x, y in pairs),
            losses=sum(x < y for x, y in pairs),
        )
    return dict(
        budget=b,
        cases=len(rows),
        arms=sum(r["allowed"] for r in rows),
        ceiling=sum(r["ceiling"]["outside"] for r in rows),
        shadow_calls=sum(r["shadow_inputs"] for r in rows),
        clean_calls=sum(r["plan_inputs"] for r in rows),
        methods=methods,
    )


def run(workers: int) -> dict[str, Any]:
    spec = read_json(PROTOCOL)
    data = read_json(BASE / "results/labels-v1.json")
    policy = read_json(BASE / "results/labels-policy-v1.json")
    if (
        sha256(PROTOCOL.read_bytes()).hexdigest() != LOCK
        or spec["source"] != SOURCE
        or policy["protocol"] != read_json(BASE / "labels-design-v1.json")["source"]
        or len(data["cases"]) != 132
    ):
        raise ValueError("Study metadata")
    inputs = list(zip(data["cases"], policy["cases"], strict=True))
    jobs = [
        (key, seed, [(x, y) for x, y in inputs if x["dataset"] == key and x["seed"] == seed])
        for key in ("emg", "har")
        for seed in SEEDS
    ]
    with ProcessPoolExecutor(workers) as pool:
        rows = [row for group in pool.map(batch, jobs) for row in group]
    if len(rows) != 132:
        raise ValueError("Incomplete")
    baseline = read_json(BASE / "results/labels-design-v1.json")
    if baseline["protocol"] != SOURCE:
        raise ValueError("Bank mismatch")
    for row, prior in zip(rows, baseline["cases"], strict=True):
        for key in ("seed", "dataset", "owner", "clean", "stale", "ceiling"):
            compare(row[key], prior[key])
        for name, order in prior["orders"].items():
            compare(row["orders"][name], order)
        for key in ("clean", "stale"):
            row.pop(key)
    hist = {
        name: [summary([r for r in rows if name in ("all", r["dataset"])], b) for b in BUDGETS]
        for name in ("all", "har", "emg")
    }
    return dict(schema=spec["schema"], protocol=LOCK, summary=hist, cases=rows)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--workers", type=int, choices=range(1, 7), default=3)
    dest = p.add_mutually_exclusive_group(required=True)
    dest.add_argument("--output", type=Path)
    dest.add_argument("--check", type=Path)
    args = p.parse_args()
    report = run(args.workers)
    if args.check:
        compare(report, read_json(args.check))
    else:
        with args.output.open("x", encoding="utf-8") as stream:
            json.dump(report, stream, allow_nan=False, separators=(",", ":"))
            stream.write("\n")
    print(json.dumps(report["summary"], indent=2))


if __name__ == "__main__":
    main()
