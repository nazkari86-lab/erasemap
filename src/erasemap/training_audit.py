"""Pair the SQLite/Qdrant row audit with real replay under a limited checkpoint budget."""

from __future__ import annotations

from typing import Any

from erasemap.checkpoint_placement import Layout, evaluate, optimize, profiles
from erasemap.continuation import TRAIN, Study, schedule
from erasemap.neural_replay import ASSIGNMENT, Archive, NeuralStudy, fresh, recover
from erasemap.neural_state import SEEDS, Samples, samples, steps
from erasemap.ridge_state import Row


def collect(records: list[tuple[int, Row]]) -> dict[int, Samples]:
    groups: dict[int, list[Row]] = {}
    for person, row in records:
        groups.setdefault(person, []).append(row)
    return {p: samples(tuple(rows)) for p, rows in groups.items()}


def restricted(archive: Archive, keys: Layout, broken: tuple[int, int] | None) -> Archive:
    allowed = set(keys) | {(i, len(owners)) for i, owners in enumerate(ASSIGNMENT)}
    blobs = {k: v for k, v in archive.entries.items() if k in allowed}
    if broken is not None:
        blobs[broken] = b"unreadable"
    return Archive(blobs, archive.inventory)


def run_neural(
    data: Study,
    case: dict[str, Any],
    records: list[tuple[int, Row]],
    seed: int,
    budget: int,
    damage: bool,
) -> dict[str, Any]:
    if (
        type(budget) is not int
        or not 0 <= budget <= 16
        or (budget == 0 and damage)
        or type(damage) is not bool
        or type(seed) is not int
        or seed not in SEEDS
    ):
        raise ValueError("Invalid neural settings")
    deleted = case["deleted"]
    training = NeuralStudy(seed, data.data)
    retained = collect(records)
    neural = training.run(deleted[0], len(deleted), recovered=retained)
    if (
        neural["training_rows"] != case["rows"]["retained"]
        or neural["deleted"] != deleted
        or neural["test_rows"] != case["test_windows"]
    ):
        raise ValueError("Mismatch between row and training checks")

    workloads = [schedule(p, n) for p in TRAIN for n in range(1, 6)]
    table = profiles(ASSIGNMENT, {p: steps(len(r)) for p, r in training.people.items()}, workloads)
    nominal = optimize(table, robust=False)[budget]
    robust = optimize(table, robust=True)[budget]
    reference = fresh(seed, retained)
    for_record = profiles(
        ASSIGNMENT, {p: steps(len(r)) for p, r in training.people.items()}, [tuple(deleted)]
    )
    outcomes = {}
    for name, solution in (("nominal", nominal), ("robust", robust)):
        key = solution.worst_key if damage else None
        candidate, trace = recover(
            seed, retained, restricted(training.archive, solution.layout, key)
        )
        observed = sum(x["steps"] for x in trace)
        remaining = tuple(k for k in solution.layout if k != key)
        if observed != evaluate(for_record, remaining).nominal:
            raise ValueError("Observed training work differs from plan")
        outcomes[name] = dict(
            layout=[list(k) for k in solution.layout],
            unavailable=list(key) if key else None,
            steps=observed,
            trace=trace,
            exact=candidate == reference,
            nominal_total=solution.nominal,
            worst_total=solution.worst,
        )
    neural["placement"] = dict(budget=budget, damage=damage, policies=outcomes)
    neural["passed"] = bool(
        neural["results"]["replay"]["exact"] and all(o["exact"] for o in outcomes.values())
    )
    return neural


def joint(start: int, length: int, seed: int, budget: int, damage: bool) -> dict[str, Any]:
    study = Study()
    records: list[tuple[int, Row]] = []
    case = study.run(start, length, recovered_rows=records)
    case["neural"] = run_neural(study, case, records, seed, budget, damage)
    case["schema"] = "erasemap.joint.v1"
    return case
