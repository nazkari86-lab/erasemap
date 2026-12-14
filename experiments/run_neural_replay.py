"""Reproduce the fixed HAR experiment, verifying all single deletions against torch."""

from __future__ import annotations

import argparse
import gzip
import json
import math
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
from pathlib import Path
from typing import Any

from erasemap.continuation import ATOL, TRAIN
from erasemap.neural_replay import NeuralStudy
from erasemap.neural_state import SCHEMA, SEEDS, distance
from erasemap.proof_bundle import canonical_json, commitment
from experiments.run_continuation import BASE, compare, read_json

PROTOCOL = BASE / "har-mlp-v1.json"
ORACLE = BASE / "results" / "har-mlp-torch.json.gz"


def check_reference(actual: dict[str, Any], truth: dict[str, Any]) -> float:
    compare([actual["seed"], actual["owner"]], [truth["seed"], truth["owner"]])
    worst = 0.0
    for phase in ("clean", "future", "stale", "reset"):
        a, b = actual[phase], truth[phase]
        for key in ("weights", "velocity"):
            if any(type(x) is not float or not math.isfinite(x) for x in b[key]):
                raise ValueError("Invalid dense PyTorch parameter")
            worst = max(worst, distance(a[key], b[key]))
        for field in ("correct", "changed") if phase in ("stale", "reset") else ("correct",):
            compare(a[field], b[field])
    if worst > ATOL:
        raise ValueError("Mismatch with PyTorch SGD")
    return worst


def verify_case(case: dict[str, Any]) -> None:
    rows = case["results"]
    work = case["work"]
    if not 0 <= work["replay"] <= work["affected"] <= work["full"]:
        raise ValueError("Impossible replay work")
    for name, current in rows.items():
        if current["now"] or current["state_gap"]["weights"]:
            raise ValueError("Initial weights differ")
        if name == "replay":
            if (
                not current["exact"]
                or current["after"]
                or current["status"] != "MATCH_WITHIN_TEST"
                or current["all_probes"]["status"] != "MATCH_WITHIN_TEST"
            ):
                raise ValueError("Checkpoint replay not exact")
        elif current["exact"] or current["status"] != "DIFFERENT":
            raise ValueError("Unexpected injected control")


def seed_run(args: tuple[int, list[dict[str, Any]]]) -> tuple[list[dict[str, Any]], float]:
    seed, refs = args
    study = NeuralStudy(seed)
    cases = []
    maximum = 0.0
    for start, ref in zip(TRAIN, refs, strict=True):
        for k in range(1, 6):
            out: dict[str, Any] = {}
            case = study.run(start, k, reference=out if k == 1 else None)
            if k == 1:
                maximum = max(maximum, check_reference(out, ref))
            verify_case(case)
            cases.append(case)
        print(f"seed {seed}, start {start}, {len(cases)}/100", flush=True)
    return cases, maximum


def summary(cases: list[dict[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for name in ("stale", "reset", "replay"):
        variants = [c["results"][name] for c in cases]
        result[name] = {
            "changed_answers": sum(v["after"] > 0 for v in variants),
            "changed_velocity": sum(v["state_gap"]["velocity"] > ATOL for v in variants),
            "changed_future_weights": sum(v["future_gap"]["weights"] > ATOL for v in variants),
            "answers_range": [fn(v["after"] for v in variants) for fn in (min, max)],
            "total_answers_changed": sum(v["after"] for v in variants),
            "detected_all": sum(v["all_probes"]["status"] == "DIFFERENT" for v in variants),
            "detected_single": sum(v["single_probe"]["status"] == "DIFFERENT" for v in variants),
            "exact": sum(v["exact"] for v in variants),
        }
    result["count"] = len(cases)
    result["steps"] = {
        method: sum(c["work"][method] for c in cases) for method in ("replay", "affected", "full")
    }
    result["correct_range"] = [fn(c["future_correct"] for c in cases) for fn in (min, max)]
    return result


def run(workers: int, oracle: Path = ORACLE) -> dict[str, Any]:
    blob = oracle.read_bytes()
    raw = gzip.decompress(blob) if oracle.suffix == ".gz" else blob
    truth = json.loads(raw)
    if truth["schema"] != SCHEMA or len(truth["cases"]) != len(SEEDS) * len(TRAIN):
        raise ValueError("Incomplete torch reference")
    args = [(seed, [c for c in truth["cases"] if c["seed"] == seed]) for seed in SEEDS]
    if workers == 1:
        results = list(map(seed_run, args))
    else:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(seed_run, args))
    cases = [c for group, _ in results for c in group]
    maximum = max(v for _, v in results)
    print(f"60 PyTorch refits. Maximum absolute error {maximum:.12g}", flush=True)
    return dict(
        schema=SCHEMA,
        protocol=sha256(PROTOCOL.read_bytes()).hexdigest(),
        torch=truth["torch_version"],
        reference=sha256(raw).hexdigest(),
        max_absolute_error=maximum,
        all=summary(cases),
        single=summary([c for c in cases if len(c["deleted"]) == 1]),
        by_length=[summary([c for c in cases if len(c["deleted"]) == k]) for k in range(1, 6)],
        labels=commitment([c["labels_digest"] for c in cases]),
        cases=cases,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", type=Path)
    mode.add_argument("--check", type=Path)
    mode.add_argument("--reference", type=Path, help="Validate newly generated PyTorch reference")
    parser.add_argument("--workers", type=int, choices=[1, 2, 3], default=1)
    args = parser.parse_args()
    output = run(args.workers, args.reference or ORACLE)
    if args.write:
        with args.write.open("xb") as file:
            file.write(canonical_json(output) + b"\n")
    if args.check:
        compare(output, read_json(args.check))
    if args.reference:
        baseline = read_json(BASE / "results" / "har-mlp-v1.json")
        compare(output["cases"], baseline["cases"])
    print(output["all"])
    print("300 HAR neural replay cases checked.", output["labels"])


if __name__ == "__main__":
    main()
