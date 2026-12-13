"""Measure paired elapsed times with and without reuse of recovery witnesses."""

from __future__ import annotations

import argparse
import json
import platform
from pathlib import Path
from statistics import median
from time import perf_counter_ns
from typing import TypeAlias

from erasemap.temporal import (
    RSEProtocol,
    StabilizationControl,
    TemporalTransition,
    TransitionCoverage,
    TransitionObservation,
)
from erasemap.witness_cut import witness_stabilization_cut
from experiments.run_witness_cut_stress import CASES, FAMILIES, SEED, fixture

Fixture: TypeAlias = tuple[
    frozenset[str],
    tuple[TemporalTransition, ...],
    TransitionCoverage,
    RSEProtocol,
    tuple[StabilizationControl, ...],
]
GROUPS = {"original": 0, "with_128_inactive_transitions": 128}
REPEATS = 20
METHODS = (False, True)


def cases(extra_transitions: int) -> list[Fixture]:
    protocol = RSEProtocol("dense-witness-cut-v1", frozenset({"residual"}))
    # No transition adds this prerequisite, so these edges cannot change a verdict.
    extras = tuple(
        TemporalTransition(
            f"idle-{index:03d}",
            frozenset({"idle-prerequisite"}),
            frozenset({f"idle-fact-{index}"}),
        )
        for index in range(extra_transitions)
    )
    extra_observations = tuple(
        TransitionObservation(f"obs-{edge.id}", "sensor", edge.id, True) for edge in extras
    )
    inputs = []
    for index in range(CASES):
        initial, transitions, coverage, controls, _ = fixture(
            SEED + index, FAMILIES[index % len(FAMILIES)]
        )
        inputs.append(
            (
                initial,
                transitions + extras,
                TransitionCoverage(
                    coverage.required_sensor_ids, coverage.observations + extra_observations
                ),
                protocol,
                controls,
            )
        )
    return inputs


def measure(inputs: list[Fixture]) -> dict[str, object]:
    expected = [witness_stabilization_cut(*data, reuse_witnesses=False) for data in inputs]
    enabled = [witness_stabilization_cut(*data, reuse_witnesses=True) for data in inputs]
    if [plan for plan, _ in expected] != [plan for plan, _ in enabled]:
        raise RuntimeError("Search variants disagree on the result before timing.")

    checks = {
        "without_reuse": sum(count for _, count in expected),
        "with_reuse": sum(count for _, count in enabled),
    }
    timings = []
    for index in range(REPEATS):
        elapsed = {}
        # Reverse each pair to balance warm-up and scheduling order.
        order = METHODS if index % 2 == 0 else METHODS[::-1]
        for reuse in order:
            start = perf_counter_ns()
            for data in inputs:
                witness_stabilization_cut(*data, reuse_witnesses=reuse)
            key = "with_reuse" if reuse else "without_reuse"
            elapsed[key] = perf_counter_ns() - start
        timings.append(elapsed)

    ratios = [pair["without_reuse"] / pair["with_reuse"] for pair in timings]
    return {
        "cases": len(inputs),
        "reachability_checks": checks,
        "median_ms": {key: median(pair[key] for pair in timings) / 1_000_000 for key in checks},
        "median_paired_speed_ratio": median(ratios),
        "paired_speed_ratio_range": [min(ratios), max(ratios)],
        "pairs_with_lower_elapsed_time": sum(ratio > 1 for ratio in ratios),
        "timings_ns": timings,
    }


def run(hardware: str) -> dict[str, object]:
    original = cases(GROUPS["original"])
    expanded = cases(GROUPS["with_128_inactive_transitions"])
    for first, second in zip(original, expanded, strict=True):
        left = witness_stabilization_cut(*first)
        right = witness_stabilization_cut(*second)
        if left != right:
            raise RuntimeError("Inactive transitions changed an outcome or replay count.")
    return {
        "schema_version": "erasemap-witness-cut-timing-v1",
        "scope": "local project-authored solver-only timing",
        "machine": {
            "description": hardware,
            "os": platform.system(),
            "os_release": platform.release(),
            "architecture": platform.machine(),
            "python": platform.python_version(),
        },
        "pairs_per_group": REPEATS,
        "groups": {
            "original": measure(original),
            "with_128_inactive_transitions": measure(expanded),
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--hardware", default="operator did not specify hardware")
    args = parser.parse_args()
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(run(args.hardware), stream, ensure_ascii=False, indent=2)
        stream.write("\n")


if __name__ == "__main__":
    main()
