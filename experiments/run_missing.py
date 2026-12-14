"""Reproduce the loss study without installing PyTorch."""

from __future__ import annotations

import argparse
import gzip
import json
from concurrent.futures import ProcessPoolExecutor, as_completed
from hashlib import sha256
from pathlib import Path
from typing import Any

from erasemap.missing_replay import SCHEMA
from erasemap.missing_study import series
from erasemap.neural_replay import Ensemble
from erasemap.neural_state import SEEDS
from erasemap.proof_bundle import canonical_json
from erasemap.stream_data import ROUNDS
from experiments.run_continuation import BASE, compare, read_json
from experiments.run_stream import DATASETS, ORACLE, verify_round

PROTOCOL = BASE / "missing-v1.json"
REPORT = BASE / "results/missing-v1.json"


def verify(
    name: str, seed: int, start: int, truth: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], float]:
    gaps: list[float] = []

    def check(info: dict[str, Any], model: Ensemble) -> None:
        gaps.append(verify_round(info, model, truth[len(gaps)]))

    case = series(name, seed, start, check)
    if len(gaps) != ROUNDS:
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
        cases=[case for k in keys for case in cases[k][0]],
    )


def check_counts(report: dict[str, Any], oracle: Any) -> None:
    cases = report["cases"]
    if len(cases) != 240:
        raise ValueError("Missing trial")
    compare(oracle, [{k: v for k, v in case.items() if k != "tests"} for case in cases])
    print("Matched 240 targets, counts and per-loss costs against subset enumeration.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", type=Path)
    mode.add_argument("--check", type=Path)
    parser.add_argument("--workers", type=int, default=4, choices=range(1, 7))
    parser.add_argument("--oracle", type=Path)
    args = parser.parse_args()
    if not args.oracle:
        parser.error("Supply --oracle from scripts/verify_missing_blocks.py")
    report = train(args.workers)
    check_counts(report, read_json(args.oracle))
    if args.write:
        with args.write.open("xb") as out:
            out.write(canonical_json(report) + b"\n")
    else:
        compare(read_json(args.check), report)
    print("Verified 240 states against PyTorch. Max difference", report["max_gap"])


if __name__ == "__main__":
    main()
