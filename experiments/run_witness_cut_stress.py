"""Compare witness branching with exhaustive references on generated finite systems."""

from __future__ import annotations

import argparse
import json
import random
from collections import Counter
from itertools import combinations
from pathlib import Path
from unittest.mock import patch

from erasemap.temporal import (
    RSEProtocol,
    RSEVerdict,
    StabilizationControl,
    StabilizationStatus,
    TemporalTransition,
    TransitionCoverage,
    TransitionObservation,
    evaluate_rse,
    exact_stabilization_cut,
)
from erasemap.witness_cut import witness_stabilization_cut
from experiments.run_witness_cut import oracle

SEED = 6_842_191
CASES = 256
FAMILIES = ("branching", "cycles", "alternatives", "overlapping")


def cost_ordered_reference(initial, transitions, coverage, protocol, controls):
    """Deduplicate guard sets and replay them in the same priority order."""
    best = {}
    legal = tuple(sorted((item for item in controls if item.permitted), key=lambda item: item.id))
    for size in range(len(legal) + 1):
        for selected in combinations(legal, size):
            guards = frozenset(name for item in selected for name in item.guarded_transition_ids)
            key = sum(item.cost for item in selected), size, tuple(item.id for item in selected)
            if guards not in best or key < best[guards]:
                best[guards] = key
    checks = 0
    for guards, key in sorted(best.items(), key=lambda item: item[1]):
        checks += 1
        report = evaluate_rse(
            initial, transitions, coverage, protocol, guarded_transition_ids=guards
        )
        if report.verdict is RSEVerdict.RSE_VERIFIED:
            return key, checks
        if not report.coverage.complete or not report.snapshot_complete:
            break
    return None, checks


def fixture(
    seed: int, family: str
) -> tuple[
    frozenset[str],
    tuple[TemporalTransition, ...],
    TransitionCoverage,
    tuple[StabilizationControl, ...],
    bool,
]:
    rng = random.Random(seed)
    facts = ["start", "a", "b", "c", "d", "gate"]
    # Randomize prices, support facts and permitted controls over distinct topologies.
    patterns = {
        "branching": [("start", "a"), ("start", "b"), ("a", "sink"), ("b", "sink")],
        "cycles": [("start", "a"), ("a", "b"), ("b", "a"), ("b", "sink")],
        "alternatives": [("start", "a"), ("a", "b"), ("b", "sink"), ("start", "sink")],
        "overlapping": [("start", "a"), ("a", "b"), ("a", "c"), ("b", "sink"), ("c", "sink")],
    }
    transitions = []
    for i, (source, destination) in enumerate(patterns[family]):
        requires = {source} | ({"gate"} if rng.random() < 0.23 else set())
        forbids = {"gate"} if "gate" not in requires and rng.random() < 0.23 else set()
        removes = {source} if source != "start" and rng.random() < 0.35 else set()
        adds = {"residual" if destination == "sink" else destination}
        transitions.append(
            TemporalTransition(
                f"t{i}",
                frozenset(requires),
                frozenset(adds),
                frozenset(removes),
                frozenset(forbids),
            )
        )
    for i in range(4):
        source, destination = rng.sample(facts, 2)
        transitions.append(
            TemporalTransition(
                f"x{i}",
                frozenset({source}),
                frozenset({destination}),
                frozenset({source} if rng.random() < 0.5 else ()),
            )
        )
    names = [t.id for t in transitions]
    controls = [
        StabilizationControl(
            f"single-{name}", rng.randrange(8), frozenset({name}), rng.random() < 0.85
        )
        for name in names
    ]
    controls.extend(
        StabilizationControl(f"bundle-{i}", rng.randrange(11), frozenset(rng.sample(names, 3)))
        for i in range(2)
    )
    initial = frozenset(["start", *rng.sample(facts[1:], rng.randrange(3))])
    covered = rng.random() > 0.10
    coverage = TransitionCoverage(
        frozenset({"sensor"}),
        tuple(
            TransitionObservation(f"o-{t.id}", "sensor", t.id, covered or n > 0)
            for n, t in enumerate(transitions)
        ),
    )
    return initial, tuple(transitions), coverage, tuple(controls), covered


def solve(seed, family):
    initial, transitions, coverage, controls, covered = fixture(seed, family)
    protocol = RSEProtocol("dense-witness-cut-v1", frozenset({"residual"}))
    reference, subsets = oracle(initial, transitions, controls, covered)
    plan, checks = witness_stabilization_cut(initial, transitions, coverage, protocol, controls)
    previous, previous_checks = witness_stabilization_cut(
        initial, transitions, coverage, protocol, controls, reuse_witnesses=False
    )
    with patch("erasemap.temporal.evaluate_rse", wraps=evaluate_rse) as replay:
        exhaustive = exact_stabilization_cut(initial, transitions, coverage, protocol, controls)
    observed = (plan.total_cost, len(plan.control_ids), plan.control_ids) if plan.complete else None
    old = (
        (exhaustive.total_cost, len(exhaustive.control_ids), exhaustive.control_ids)
        if exhaustive.complete
        else None
    )
    ordered, ordered_checks = cost_ordered_reference(
        initial,
        transitions,
        coverage,
        protocol,
        controls,
    )
    if plan != previous or observed != reference or old != reference or ordered != reference:
        raise RuntimeError(f"Reference disagreement for {family}, seed {seed}.")
    budgeted, calls = witness_stabilization_cut(
        initial,
        transitions,
        coverage,
        protocol,
        controls,
        max_checks=2,
    )
    if calls > 2 or (budgeted.complete and budgeted.control_ids != plan.control_ids):
        raise RuntimeError(f"Budgeted solver produced an unsupported plan for seed {seed}.")
    return {
        "seed": seed,
        "family": family,
        "result": plan.status.value,
        "optimum": observed,
        "checks": checks,
        "checks_without_witness_reuse": previous_checks,
        "reference_checks": replay.call_count,
        "reference_subsets": subsets,
        "deduplicated_reference_checks": ordered_checks,
        "budget_2_result": budgeted.status.value,
    }


def state_limit_checks():
    transitions = (
        TemporalTransition("residual", frozenset({"b"}), frozenset({"residual"})),
        TemporalTransition("step", frozenset({"a"}), frozenset({"b"})),
        TemporalTransition("tail", frozenset({"b"}), frozenset({"c"})),
    )
    coverage = TransitionCoverage(
        frozenset({"sensor"}),
        tuple(TransitionObservation(t.id, "sensor", t.id, True) for t in transitions),
    )
    controls = (StabilizationControl("block", 1, frozenset({"residual"})),)
    out = {}
    for limit in (1, 2):
        plan, checks = witness_stabilization_cut(
            frozenset({"a"}),
            transitions,
            coverage,
            RSEProtocol("state-limit-demo", frozenset({"residual"}), max_reachable_states=limit),
            controls,
        )
        if (plan.status, plan.report.verdict, checks) != (
            StabilizationStatus.UNVERIFIED,
            RSEVerdict.STATE_LIMIT,
            limit,
        ):
            raise RuntimeError(f"Incorrect state-limit behavior for limit {limit}.")
        out[str(limit)] = {"result": plan.status, "reason": plan.report.verdict, "replays": checks}
    return out


def run():
    rows = [solve(SEED + index, FAMILIES[index % len(FAMILIES)]) for index in range(CASES)]
    return {
        "protocol": "dense-witness-cut-v2",
        "scope": "local synthetic cases, generated by the project",
        "first_seed": SEED,
        "cases": len(rows),
        "families": dict(Counter(row["family"] for row in rows)),
        "outcomes": dict(Counter(row["result"] for row in rows)),
        "checks": sum(row["checks"] for row in rows),
        "checks_without_witness_reuse": sum(row["checks_without_witness_reuse"] for row in rows),
        "reuse_comparison": {
            "fewer": sum(row["checks"] < row["checks_without_witness_reuse"] for row in rows),
            "same": sum(row["checks"] == row["checks_without_witness_reuse"] for row in rows),
            "more": sum(row["checks"] > row["checks_without_witness_reuse"] for row in rows),
        },
        "reference_checks": sum(row["reference_checks"] for row in rows),
        "reference_subsets": sum(row["reference_subsets"] for row in rows),
        "deduplicated_reference_checks": sum(row["deduplicated_reference_checks"] for row in rows),
        "check_comparison": {
            "fewer": sum(row["checks"] < row["deduplicated_reference_checks"] for row in rows),
            "same": sum(row["checks"] == row["deduplicated_reference_checks"] for row in rows),
            "more": sum(row["checks"] > row["deduplicated_reference_checks"] for row in rows),
        },
        "budget_2_outcomes": dict(Counter(row["budget_2_result"] for row in rows)),
        "state_limit": state_limit_checks(),
        "rows": rows,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = json.dumps(run(), indent=2) + "\n"
    with args.output.open("x", encoding="utf-8") as stream:
        stream.write(result)
