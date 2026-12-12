"""Reproducible, project-authored comparison on finite transition systems."""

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
    TemporalTransition,
    TransitionCoverage,
    TransitionObservation,
    evaluate_rse,
    exact_stabilization_cut,
)
from erasemap.witness_cut import witness_stabilization_cut


def oracle(initial, transitions, controls, covered):
    """Enumerate control subsets and explore states without the product replay or selector."""
    legal = [control for control in controls if control.permitted]
    if not covered:
        return None, 0
    examined = 0
    options = []
    for count in range(len(legal) + 1):
        for selected in combinations(legal, count):
            examined += 1
            blocked = {name for item in selected for name in item.guarded_transition_ids}
            seen = {initial}
            pending = [initial]
            safe = True
            while pending:
                current = pending.pop()
                if "residual" in current:
                    safe = False
                    break
                for edge in transitions:
                    if edge.id in blocked or edge.requires - current or edge.forbids & current:
                        continue
                    following = frozenset(current.difference(edge.removes).union(edge.adds))
                    if following not in seen:
                        seen.add(following)
                        pending.append(following)
            if safe:
                ids = tuple(sorted(item.id for item in selected))
                options.append((sum(item.cost for item in selected), len(ids), ids))
    return min(options, default=None), examined


def fixture(seed, family, index):
    rng = random.Random(seed)
    edge_data = {
        "restore": [("a", "s", "residual"), ("b", "s", "residual")],
        "sync": [("a", "s", "mid"), ("b", "mid", "residual")],
        "reindex": [
            ("a", "s", "x"),
            ("b", "s", "y"),
            ("c", "x", "residual"),
            ("d", "y", "residual"),
        ],
        "retry": [
            ("a", "s", "x"),
            ("b", "x", "y"),
            ("c", "y", "x"),
            ("d", "y", "residual"),
        ],
    }[family]
    transitions = [
        TemporalTransition(name, frozenset({source}), frozenset({target}))
        for name, source, target in edge_data
    ]
    if family == "retry":
        # Model a queue step that consumes its input and a guard fact that can block replay.
        transitions[1] = TemporalTransition(
            "b",
            frozenset({"x"}),
            frozenset({"y"}),
            frozenset({"x"}),
            frozenset({"disabled"}),
        )
    # Unrelated branches are executable but cannot reach the residual endpoint.
    for number in range(4):
        noise = f"noise-{number}"
        transitions.append(TemporalTransition(noise, frozenset({"s"}), frozenset({noise})))
    edge_ids = [edge.id for edge in transitions]
    controls = [
        StabilizationControl(
            f"single-{name}", rng.randrange(1, 9), frozenset({name}), rng.random() > 0.16
        )
        for name in edge_ids
    ]
    for number in range(3):
        controls.append(
            StabilizationControl(
                f"bundle-{number}", rng.randrange(0, 13), frozenset(rng.sample(edge_ids, 2))
            )
        )
    covered = index % 10 not in {1, 2}
    if index % 10 == 3:
        initial = frozenset({"residual"})
    elif index % 10 == 0:
        initial = frozenset()
    else:
        initial = frozenset({"s"})
    coverage = TransitionCoverage(
        frozenset({"sensor"}),
        tuple(
            TransitionObservation(f"obs-{edge.id}", "sensor", edge.id, covered or i > 0)
            for i, edge in enumerate(transitions)
        ),
    )
    return initial, tuple(transitions), coverage, tuple(controls), covered


def sparse_scale_check():
    initial, transitions, coverage, controls, _ = fixture(2026121300, "sync", 4)
    noise = tuple(
        TemporalTransition(f"disconnected-{i}", frozenset({"absent"}), frozenset({f"n{i}"}))
        for i in range(1000 - len(transitions))
    )
    extended = (*transitions, *noise)
    extended_coverage = TransitionCoverage(
        coverage.required_sensor_ids,
        (
            *coverage.observations,
            *(TransitionObservation(f"obs-{edge.id}", "sensor", edge.id, True) for edge in noise),
        ),
    )
    all_controls = (
        *controls,
        *(StabilizationControl(edge.id, 1, frozenset({edge.id})) for edge in noise),
    )
    protocol = RSEProtocol("sparse-control-scale-v1", frozenset({"residual"}))
    reference, _ = oracle(initial, transitions, controls, True)
    plan, checks = witness_stabilization_cut(
        initial, extended, extended_coverage, protocol, all_controls, max_checks=50
    )
    observed = (plan.total_cost, len(plan.control_ids), plan.control_ids) if plan.complete else None
    assert observed == reference
    return {
        "transitions": len(extended),
        "controls": len(all_controls),
        "max_replays": 50,
        "observed_replays": checks,
        "optimum_matches_small_core": True,
        "minimum_cost": plan.total_cost,
        "controls_selected": plan.control_ids,
    }


def run():
    rows = []
    protocol = RSEProtocol("witness-cut-v1", frozenset({"residual"}))
    for family_index, family in enumerate(("restore", "sync", "reindex", "retry")):
        for index in range(32):
            seed = 2026121200 + family_index * 100 + index
            initial, transitions, coverage, controls, covered = fixture(seed, family, index)
            expected, checked = oracle(initial, transitions, controls, covered)
            plan, replays = witness_stabilization_cut(
                initial, transitions, coverage, protocol, controls
            )
            with patch("erasemap.temporal.evaluate_rse", wraps=evaluate_rse) as old_replay:
                previous = exact_stabilization_cut(
                    initial, transitions, coverage, protocol, controls
                )
            previous_replays = old_replay.call_count
            observed = (
                (plan.total_cost, len(plan.control_ids), plan.control_ids)
                if plan.complete
                else None
            )
            old = (
                (previous.total_cost, len(previous.control_ids), previous.control_ids)
                if previous.complete
                else None
            )
            if expected != old or expected != observed:
                raise AssertionError((family, index, expected, old, observed))
            baseline, _ = witness_stabilization_cut(
                initial, transitions, coverage, protocol, (), max_checks=1
            )
            rows.append(
                {
                    "family": family,
                    "seed": seed,
                    "index": index,
                    "exit": plan.status.value,
                    "optimal": observed,
                    "replays": replays,
                    "previous_replays": previous_replays,
                    "enumerated_subsets": checked,
                    "without_prove_false_confirmation": "residual" not in initial
                    and baseline.report.verdict != RSEVerdict.RSE_VERIFIED,
                    "baseline": baseline.report.verdict.value,
                    "budget_1": witness_stabilization_cut(
                        initial,
                        transitions,
                        coverage,
                        protocol,
                        controls,
                        max_checks=1,
                    )[0].status.value,
                }
            )
    return {
        "source": "Local synthetic development cases with deterministic seeds",
        "sparse_scale_check": sparse_scale_check(),
        "cases": len(rows),
        "families": dict(Counter(row["family"] for row in rows)),
        "matches_exhaustive_and_previous": len(rows),
        "baseline_verdicts": dict(Counter(row["baseline"] for row in rows)),
        "positive_cost_cases": sum(bool(row["optimal"] and row["optimal"][0]) for row in rows),
        "verified_plans": sum(row["optimal"] is not None for row in rows),
        "without_prove_false_confirmation": sum(
            row["without_prove_false_confirmation"] for row in rows
        ),
        "replays": sum(row["replays"] for row in rows),
        "previous_replays": sum(row["previous_replays"] for row in rows),
        "enumerated_subsets": sum(row["enumerated_subsets"] for row in rows),
        "rows": rows,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(run(), stream, indent=2)
        stream.write("\n")
