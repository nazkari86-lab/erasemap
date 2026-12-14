"""Compare selectors at identical candidate budgets on an allowed multi-model bank."""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from typing import Any

from erasemap.adam_study import Adam, AdamStudy, _fit
from erasemap.label_design import assess, plan
from erasemap.label_policy import BUDGETS
from erasemap.label_study import Ensemble
from erasemap.neural_state import SEEDS, SHARDS, gradient
from experiments.run_continuation import BASE, compare, read_json
from experiments.run_label_policy import LOCK as SOURCE

LOCK = "657c010b368e596dcc9e3191f20d43d4eaf4f60e7524e4373162b36b446b4117"
PROTOCOL = BASE / "labels-design-v1.json"


def design(study: AdamStudy, row: dict[str, Any], ref: dict[str, Any]) -> dict[str, Any]:
    name, seed, owner = study.data.name, study.seed, row["owner"]
    if any(r["dataset"] != name or r["owner"] != owner or r["seed"] != seed for r in (row, ref)):
        raise ValueError("Study mismatch")
    shard = study.data.owners.index(owner) % SHARDS
    route = study.data.owners[shard::SHARDS]
    kept = tuple(x for x in route if x != owner)
    state = _fit(study.data, Adam.initial(seed, shard), kept)

    def model(x: Adam) -> Ensemble:
        return Ensemble((*study.original[:shard], x, *study.original[shard + 1 :]))

    # Independently reconstruct the schedules. No stale response is used for selection.
    batches = []
    for p in kept:
        for session in (1, 2):
            part = study.data.parts[p, session]
            batches.extend((part[:32], part[-32:]))
            if name == "emg" and session == 2:
                batches.append(part[:30])
    gradients = [gradient(state.weights, x) for x in batches]
    allowed = [model(state.advance(g)) for g in gradients]
    anchors = tuple(study.data.test[i][1] for pair in row["pairs"][:4] for i in pair)
    bank, table, orders, n = plan(allowed, anchors)
    old = study.original[shard]
    stale = replace(state, first=old.first, second=old.second)
    dirty = [model(stale.advance(g))(bank) for g in gradients]
    legal = [r["clean"] for r in ref["arms"]]
    faults = [r["stale"] for r in ref["arms"]]
    compare([v[:8] for v in legal], [v[:8] for v in table])
    compare([v[:8] for v in faults], [v[:8] for v in dirty])
    results = {}
    for b in BUDGETS:
        scores = {k: assess(table, dirty, ids[:b]) for k, ids in orders.items()}
        scores["nominal"] = assess(legal, faults, list(range(b)))
        results[str(b)] = scores
    return dict(
        dataset=name,
        seed=seed,
        owner=owner,
        points=len(bank),
        refined=n,
        plan_inputs=len(allowed) * (8 + len(bank)) + n * 12,
        allowed=len(allowed),
        orders=orders,
        clean=table,
        stale=dirty,
        results=results,
        ceiling=assess(table, dirty, list(range(len(bank)))),
    )


def batch(
    job: tuple[str, int, list[tuple[dict[str, Any], dict[str, Any]]]],
) -> list[dict[str, Any]]:
    name, seed, items = job
    study = AdamStudy(name, seed)
    compare(list(study.data.owners), [r["owner"] for r, _ in items])
    return [design(study, row, ref) for row, ref in items]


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
        or policy["protocol"] != SOURCE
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
