"""Reproduce the bounded online checkpoint study without installing PyTorch."""

from __future__ import annotations

import argparse
import gzip
import json
from concurrent.futures import ProcessPoolExecutor, as_completed
from hashlib import sha256
from pathlib import Path
from typing import Any

from erasemap.neural_replay import Ensemble
from erasemap.neural_state import SEEDS
from erasemap.proof_bundle import canonical_json
from erasemap.resilience_study import SCHEMA, run_resilience
from erasemap.stream_data import ROUNDS
from experiments.run_continuation import BASE, compare, read_json
from experiments.run_stream import DATASETS, ORACLE, verify_round

PROTOCOL = BASE / "resilience-v1.json"
REPORT = BASE / "results/resilience-v1.json"


def verify(
    name: str, seed: int, start: int, truth: list[dict[str, Any]]
) -> tuple[dict[str, Any], float]:
    gaps: list[float] = []

    def check(info: dict[str, Any], model: Ensemble) -> None:
        gaps.append(verify_round(info, model, truth[len(gaps)]))

    case = run_resilience(name, seed, start, check)
    if not case["passed"] or len(gaps) != ROUNDS:
        raise ValueError("Replay mismatch")
    return case, max(gaps)


def train(workers: int) -> dict[str, Any]:
    raw = gzip.decompress(ORACLE.read_bytes())
    truth = json.loads(raw)["cases"]
    keys = [(name, seed, start) for name in DATASETS for seed in SEEDS for start in range(8)]
    if len(truth) != len(keys) * ROUNDS:
        raise ValueError("Incomplete reference")
    cases = {}
    with ProcessPoolExecutor(max_workers=workers) as pool:
        jobs = {
            pool.submit(verify, *key, truth[i*ROUNDS:(i+1)*ROUNDS]): key
            for i, key in enumerate(keys)
        }
        for job in as_completed(jobs):
            cases[jobs[job]] = job.result()
            print(len(cases), "/", len(keys), jobs[job], flush=True)
    return dict(
        schema=SCHEMA, protocol=sha256(PROTOCOL.read_bytes()).hexdigest(),
        torch=sha256(raw).hexdigest(), max_gap=max(case[1] for case in cases.values()),
        cases=[cases[k][0] for k in keys],
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", type=Path)
    mode.add_argument("--check", type=Path)
    mode.add_argument("--case", type=Path)
    parser.add_argument("--workers", type=int, default=4, choices=range(1, 7))
    args = parser.parse_args()
    if args.case:
        case = read_json(args.case)
        if not isinstance(case, dict) or case.get("schema") != SCHEMA or not {
            "dataset", "seed", "start"
        } <= case.keys():
            parser.error("Expected a resilience report")
        compare(run_resilience(case["dataset"], case["seed"], case["start"]), case)
        print("Matched all five steps and ten policy/fault combinations.")
        return
    report = train(args.workers)
    if args.write:
        with args.write.open("xb") as out:
            out.write(canonical_json(report) + b"\n")
    else:
        compare(read_json(args.check), report)
    print("Verified 240 states against PyTorch. Max difference", report["max_gap"])


if __name__ == "__main__":
    main()
