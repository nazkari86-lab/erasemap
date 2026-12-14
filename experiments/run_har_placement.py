"""Exhaustively verify checkpoint policies and test on different deletion sets."""

from __future__ import annotations

import argparse
from hashlib import sha256
from itertools import combinations, product
from pathlib import Path
from typing import Any

from erasemap.checkpoint_placement import Layout, evaluate, optimize, profiles
from erasemap.continuation import TRAIN, schedule
from erasemap.neural_replay import ASSIGNMENT, Archive, NeuralStudy, fresh, recover
from erasemap.neural_state import steps
from erasemap.proof_bundle import canonical_json
from experiments.run_continuation import BASE, compare, read_json

Rolls = list[tuple[int, ...]]
ShardTable = dict[tuple[int, ...], int]


def by_request(cost: dict[int, int], requests: Rolls) -> list[ShardTable]:
    """Independent cost oracle. Try each legal subset by scanning actual requests."""
    tables = []
    for group in ASSIGNMENT:
        table: ShardTable = {}
        # Each request has a fixed number of retained steps after each candidate start.
        entries = []
        for req in requests:
            if not set(group).intersection(req):
                continue
            retained = [sum(cost[x] for x in group[k:] if x not in req) for k in range(len(group))]
            entries.append((next(i for i, x in enumerate(group) if x in req), retained))
        for budget in range(len(group)):
            for layout in combinations(range(1, len(group)), budget):
                total = 0
                for first, work in entries:
                    total += work[next((p for p in reversed(layout) if p <= first), 0)]
                table[layout] = total
        tables.append(table)
    return tables


def score(tables: list[ShardTable], layout: Layout) -> tuple[int, int]:
    baseline = 0
    penalty = 0
    for i, table in enumerate(tables):
        points = tuple(p for shard, p in layout if shard == i)
        baseline += table[points]
        for remove in points:
            penalty = max(penalty, table[tuple(k for k in points if k != remove)] - table[points])
    return baseline, baseline + penalty


def exhaustive(tables: list[ShardTable]) -> tuple[int, dict[int, Layout], dict[int, Layout]]:
    normal: dict[int, tuple[int, Layout]] = {}
    safe: dict[int, tuple[int, int, Layout]] = {}
    count = 0
    for combination in product(*tables):
        keys = tuple((s, j) for s, group in enumerate(combination) for j in group)
        size = len(keys)
        intended, pessimistic = score(tables, keys)
        normal[size] = min(normal.get(size, (intended, keys)), (intended, keys))
        safe[size] = min(
            safe.get(size, (pessimistic, intended, keys)), (pessimistic, intended, keys)
        )
        count += 1
    return count, {k: v[-1] for k, v in normal.items()}, {k: v[-1] for k, v in safe.items()}


def uniform(budget: int) -> Layout:
    # Equal numbers of boundaries per shard, first shards receive extras, round half up.
    keys = []
    for s, group in enumerate(ASSIGNMENT):
        pieces = 1 + budget // len(ASSIGNMENT) + int(s < budget % len(ASSIGNMENT))
        for i in range(1, pieces):
            keys.append((s, (2 * i * len(group) + pieces) // (2 * pieces)))
    return tuple(keys)


def faults(study: NeuralStudy) -> list[dict[str, int]]:
    trials = []
    for shard, group in enumerate(ASSIGNMENT):
        for position in range(1, len(group)):
            target = group[position]
            kept = {k: v for k, v in study.people.items() if k != target}
            expected = fresh(study.seed, kept)
            for damage in ("missing", "changed"):
                entries = dict(study.archive.entries)
                key = (shard, position)
                if damage == "missing":
                    entries.pop(key)
                else:
                    entries[key] = entries[shard, position + 1]
                result, trace = recover(study.seed, kept, Archive(entries, study.archive.inventory))
                detail = trace[shard]
                if (
                    result != expected
                    or detail["retained_prefix"] != position - 1
                    or detail["fallbacks"] != 1
                ):
                    raise ValueError("Unsafe checkpoint fallback")
            trials.append(
                dict(owner=target, shard=shard, position=position, fallback_steps=detail["steps"])
            )
    return trials


def run() -> dict[str, Any]:
    study = NeuralStudy(17)
    cost = {p: steps(len(rows)) for p, rows in study.people.items()}
    fit = [schedule(p, n) for p in TRAIN for n in range(1, 6)]
    seen = set(map(frozenset, fit))
    test = [
        t for size in range(2, 6) for t in combinations(TRAIN, size) if frozenset(t) not in seen
    ]
    if len(seen) != 100 or len(test) != 21599:
        raise ValueError("Unexpected split")
    trained = profiles(ASSIGNMENT, cost, fit)
    heldout = profiles(ASSIGNMENT, cost, test)
    nominal = optimize(trained, robust=False)
    robust = optimize(trained, robust=True)
    fit_table = by_request(cost, fit)
    count, first, second = exhaustive(fit_table)
    if (
        count != 65536
        or first != {k: p.layout for k, p in nominal.items()}
        or second != {k: p.layout for k, p in robust.items()}
    ):
        raise ValueError("Disagreement with exhaustive layout search")
    test_table = by_request(cost, test)
    plans = []
    for k in sorted(first):
        item: dict[str, Any] = {"budget": k}
        for name, layout in (("uniform", uniform(k)), ("nominal", first[k]), ("robust", second[k])):
            record: dict[str, Any] = {"keys": [list(key) for key in layout]}
            for group, table, data in (("fit", fit_table, trained), ("test", test_table, heldout)):
                typical, worst = score(table, layout)
                plan = evaluate(data, layout)
                if typical != plan.nominal or worst != plan.worst:
                    raise ValueError("Direct request replay disagrees")
                record[group] = dict(typical=typical, worst=worst)
            item[name] = record
        plans.append(item)
    return dict(
        protocol=sha256((BASE / "har-placement-v1.json").read_bytes()).hexdigest(),
        fit_requests=len(fit),
        test_requests=len(test),
        exhaustive_layouts=count,
        budgets=plans,
        damage_modes=["missing", "changed"],
        replayed_faults=faults(study),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", type=Path)
    mode.add_argument("--check", type=Path)
    args = parser.parse_args()
    report = run()
    if args.write:
        with args.write.open("xb") as stream:
            stream.write(canonical_json(report) + b"\n")
    else:
        compare(report, read_json(args.check))
    print("Checked 65536 layouts, 17 budgets, 21599 held-out requests and 32 recovery faults.")


if __name__ == "__main__":
    main()
