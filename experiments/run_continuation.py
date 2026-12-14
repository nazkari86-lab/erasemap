"""Recompute public-data deletion and recovery cases. No network or third-party ML runtime."""

from __future__ import annotations

import argparse
import json
import math
import re
from collections import Counter
from hashlib import sha256
from pathlib import Path
from typing import Any

from erasemap.continuation import ATOL, FAULTS, INPUT_DIGEST, RESULTS, SCHEMA, TRAIN, Study
from erasemap.proof_bundle import canonical_json, commitment
from erasemap.ridge_state import gap
from erasemap.training_audit import joint

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "benchmark"
PROTOCOLS = ("continuation-v1.json", "continuation-stress-v1.json")


def read_json(path: Path) -> Any:
    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        obj = dict(pairs)
        if len(pairs) != len(obj):
            raise ValueError("Duplicate JSON key")
        return obj

    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)


def contracts() -> dict[str, str]:
    return {f: sha256((BASE / f).read_bytes()).hexdigest() for f in PROTOCOLS}


def run(oracle: Path | None = None) -> dict[str, Any]:
    study = Study()
    reference = None
    if oracle is not None:
        reference = read_json(oracle)["cases"]
        if len(reference) != 100:
            raise ValueError("Expected 100 SVD cases")
    cases: list[dict[str, Any]] = []
    max_gap = 0.0
    failures = []
    for i, start in enumerate(TRAIN):
        for length in range(1, 6):
            case = study.run(start, length, with_weights=True, basis=False)
            comparisons = case["comparisons"]
            for stage in ("clean", "continued"):
                state = case[stage]
                weights = state.pop("weights")
                if reference is not None:
                    ref = reference[len(cases)]
                    if ref["deleted"] != case["deleted"] or any(
                        state[key] != ref[stage][key] for key in ("n", "correct")
                    ):
                        raise ValueError(f"Mismatched reference row {len(cases)} {stage}")
                    max_gap = max(max_gap, gap(weights, ref[stage]["weights"]))
            for method in ("replay", "subtraction"):
                entry = comparisons[method]
                if (
                    entry["status"] != "MATCH_WITHIN_TEST"
                    or not entry["exact_state"]
                    or not entry["exact_next_state"]
                    or entry["weight_gap"] > ATOL
                    or entry["next_weight_gap"] > ATOL
                    or entry["changed_labels"]
                    or entry["next_changed_labels"]
                ):
                    failures.append([case["subject"], method])
            for method in FAULTS:
                entry = comparisons[method]
                if entry["status"] == "MATCH_WITHIN_TEST" or entry["exact_state"]:
                    failures.append([case["subject"], method])
            cases.append(case)
        print(f"{i + 1}/{len(TRAIN)} schedules", flush=True)
    if reference is not None:
        print(f"200 SVD fits, all counts and scores matched. Max coefficient gap {max_gap:.12g}")
        if max_gap > ATOL:
            raise ValueError("Exceeded SVD coefficient tolerance")
    overview = {}
    for method in RESULTS:
        items = [case["comparisons"][method] for case in cases]
        overview[method] = {
            "count_mismatch": sum(
                row["n"] != case["clean"]["n"] for row, case in zip(items, cases, strict=True)
            ),
            "visible_now": sum(row["weight_gap"] > ATOL for row in items),
            "state_mismatch": sum(not row["exact_state"] for row in items),
            "probe": dict(Counter(row["pair"]["status"] for row in items)),
            "weight_change_after_update": sum(row["next_weight_gap"] > ATOL for row in items),
            "label_change_after_update": sum(row["next_changed_labels"] > 0 for row in items),
            "changed_windows_range": [
                fn(row["next_changed_labels"] for row in items) for fn in (min, max)
            ],
            "verdicts": dict(Counter(row["status"] for row in items)),
        }
    return {
        "schema": SCHEMA,
        "inputs": contracts(),
        "fixture_sha256": INPUT_DIGEST,
        "schedules": len(TRAIN),
        "prefixes": len(cases),
        "failed_checks": failures,
        "test_windows": cases[0]["test_windows"],
        "initial_correct": cases[0]["before"]["correct"],
        "test_correct_range": {
            stage: [fn(c[stage]["correct"] for c in cases) for fn in (min, max)]
            for stage in ("clean", "continued")
        },
        "overview": overview,
        "case_commitment": commitment([c["evidence"] for c in cases]),
        "cases": cases,
    }


def compare(expected: Any, actual: Any, path: str = "root") -> None:
    """Allow only floating point noise. In particular True never stands for 1."""
    # Browser JSON.stringify serializes zero-valued floats as integer zeros.
    if isinstance(expected, float) and type(actual) is int:
        actual = float(actual)
    if type(expected) is not type(actual):
        raise ValueError(f"Type differs at {path}")
    if isinstance(expected, dict):
        if expected.keys() != actual.keys():
            raise ValueError(f"Keys differ at {path}")
        for key, value in expected.items():
            compare(value, actual[key], f"{path}.{key}")
    elif isinstance(expected, list):
        for i, (a, b) in enumerate(zip(expected, actual, strict=True)):
            compare(a, b, f"{path}[{i}]")
    elif isinstance(expected, float):
        if not math.isfinite(actual) or not math.isclose(
            expected, actual, abs_tol=1e-12, rel_tol=1e-10
        ):
            raise ValueError(f"Value differs at {path}")
    elif expected != actual:
        raise ValueError(f"Value differs at {path}")


def check_vector(case: dict[str, Any], vector: dict[str, Any]) -> None:
    """Cross-check claims against a fresh replay. Provenance cannot be authenticated offline."""
    if set(vector) != {
        "snapshot_sha256",
        "commit",
        "platform",
        "image",
        "observations",
        "checked_points",
    }:
        raise ValueError("Invalid Qdrant record")
    if (
        not re.fullmatch("[a-f0-9]{64}", vector["snapshot_sha256"])
        or not re.fullmatch("[a-f0-9]{40}", vector["commit"])
        or not re.fullmatch("sha256:[a-f0-9]{64}", vector["image"])
        or vector["platform"] not in ("linux/amd64", "linux/arm64")
    ):
        raise ValueError("Invalid Qdrant metadata")
    compare(case["before"]["n"], vector["checked_points"])
    observations = {}
    for phase, method, count in (
        ("live", "subtraction", "after"),
        ("restored", "old", "restored"),
        ("protected", "replay", "protected"),
    ):
        expected = case["comparisons"][method]
        observations[phase] = dict(
            rows=expected["n"],
            target=case["rows"][count],
            state=expected["state_digest"],
            continued=expected["next_digest"],
            different_answers=expected["next_changed_labels"],
        )
    compare(observations, vector["observations"])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    op = parser.add_mutually_exclusive_group(required=True)
    op.add_argument("--write", type=Path)
    op.add_argument("--check", type=Path)
    op.add_argument("--case", type=Path, help="Check a single report exported from the dashboard")
    parser.add_argument("--reference", type=Path)
    args = parser.parse_args()
    if args.case:
        if args.reference:
            parser.error("Use --reference for a complete run")
        report = read_json(args.case)
        ids = report["deleted"]
        if not isinstance(ids, list) or not ids:
            raise ValueError("No deletion prefix")
        if report.get("schema") == "erasemap.joint.v1":
            neural = report["neural"]
            settings = neural["placement"]
            replay = joint(ids[0], len(ids), neural["seed"], settings["budget"], settings["damage"])
        else:
            replay = Study().run(ids[0], len(ids))
        if "vector_replay" in report:
            check_vector(replay, report.pop("vector_replay"))
            print("Qdrant counts and state digests consistent. Snapshot provenance not verified.")
        compare(replay, report)
        if "neural" in report:
            print("Matched neural training branches and checkpoint placement.")
        print("Matched SQLite replay, all six ridge states and continuation tests.")
        return
    result = run(args.reference)
    if args.write:
        with args.write.open("xb") as stream:
            stream.write(canonical_json(result) + b"\n")
    else:
        compare(result, read_json(args.check))
    if result["failed_checks"]:
        raise ValueError(result["failed_checks"])
    print("100 prefixes verified.", result["case_commitment"])


if __name__ == "__main__":
    main()
