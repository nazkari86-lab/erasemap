"""Replay the v1 reference and exploratory coefficient-only continuation tests together."""

from __future__ import annotations

import argparse
from collections import Counter
from hashlib import sha256
from pathlib import Path
from typing import Any

from erasemap.continuation import ATOL, RESULTS, TRAIN, Study
from erasemap.proof_bundle import canonical_json, commitment
from erasemap.ridge_state import gap
from experiments.run_continuation import BASE, compare, contracts, read_json

NAME = "continuation-basis-v2.json"


def run() -> dict[str, Any]:
    source = BASE / "results" / "continuation-v1.json"
    previous = read_json(source)
    compare(contracts(), previous["inputs"])
    evidence = read_json(BASE / "results" / "har-svd.json")
    svd = BASE / "results" / "har-svd-coefficients.json"
    if (
        sha256(svd.read_bytes()).hexdigest() != evidence["local_reference_sha256"]
        or sha256(source.read_bytes()).hexdigest() != evidence["baseline_sha256"]
    ):
        raise ValueError("Reference digest mismatch")
    reference = read_json(svd)["cases"]
    if len(reference) != 100:
        raise ValueError("Incomplete SVD reference")
    maximum = 0.0
    study = Study()
    cases: list[dict[str, Any]] = []
    for i, start in enumerate(TRAIN):
        for length in range(1, 6):
            current = study.run(start, length, with_weights=True)
            ref = reference[len(cases)]
            compare(current["deleted"], ref["deleted"])
            for stage in ("clean", "continued"):
                weights = current[stage].pop("weights")
                for key in ("n", "correct"):
                    compare(current[stage][key], ref[stage][key])
                maximum = max(maximum, gap(weights, ref[stage]["weights"]))
            record = {method: current["comparisons"][method].pop("basis") for method in RESULTS}
            cases.append(
                {
                    "deleted": current["deleted"],
                    "forks": current.pop("forks"),
                    "extension": current.pop("extension"),
                    "observations": record,
                }
            )
            compare(previous["cases"][len(cases) - 1], current)
        print(f"{i + 1}/{len(TRAIN)} schedules", flush=True)
    if previous["failed_checks"] or len(cases) != len(previous["cases"]):
        raise ValueError("Invalid original results")
    if maximum > ATOL:
        raise ValueError("Coefficient tolerance exceeded")
    print(f"200 stored SVD references checked. Max absolute gap {maximum:.12g}")
    summary = {}
    for method in RESULTS:
        entries = [case["observations"][method] for case in cases]
        summary[method] = {
            "first": dict(Counter(str(row["first"] or "none") for row in entries)),
            "differ": sum(bool(row["failed"]) for row in entries),
            "gap_range": [fn(row["max_gap"] for row in entries) for fn in (min, max)],
        }
    return {
        "contract_sha256": sha256((BASE / NAME).read_bytes()).hexdigest(),
        "baseline_sha256": sha256(source.read_bytes()).hexdigest(),
        "evidence": commitment([c["evidence"] for c in previous["cases"]]),
        "cases": cases,
        "summary": summary,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--write", type=Path)
    group.add_argument("--check", type=Path)
    args = parser.parse_args()
    result = run()
    if args.write:
        with args.write.open("xb") as f:
            f.write(canonical_json(result) + b"\n")
    else:
        compare(result, read_json(args.check))
    print(result["summary"])
    print("100 paired baseline and basis cases matched stored evidence.", result["evidence"])


if __name__ == "__main__":
    main()
