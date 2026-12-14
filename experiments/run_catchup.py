"""Reproduce the historical catch-up study without installing PyTorch."""

from __future__ import annotations

import argparse
import gzip
import json
from concurrent.futures import ProcessPoolExecutor, as_completed
from hashlib import sha256
from pathlib import Path
from typing import Any

from erasemap.catchup_study import SCHEMA, run_catchup
from erasemap.neural_replay import Ensemble
from erasemap.neural_state import SEEDS
from erasemap.proof_bundle import canonical_json
from erasemap.stream_data import ROUNDS
from experiments.run_continuation import BASE, compare, read_json
from experiments.run_stream import DATASETS, ORACLE, verify_round

PROTOCOL = BASE / "catchup-v1.json"
REPORT = BASE / "results/catchup-v1.json"


def verify(
    name: str, seed: int, start: int, truth: list[dict[str, Any]]
) -> tuple[dict[str, Any], float]:
    gaps: list[float] = []

    def check(info: dict[str, Any], model: Ensemble) -> None:
        gaps.append(verify_round(info, model, truth[len(gaps)]))

    case = run_catchup(name, seed, start, check)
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
        cases=[cases[k][0] for k in keys],
    )


def check_costs(report: dict[str, Any], oracle: Any) -> None:
    computed = [
        dict(dataset=c["dataset"], seed=c["seed"], start=c["start"], target=r["round"],
             source=p["source"], stale_rows=p["stale_rows"], prefixes=p["prefixes"],
             steps=p["steps"], full=r["steps"])
        for c in report["cases"] for r in c["rounds"] for p in r["sources"]
    ]
    if len(computed) != 720:
        raise ValueError("Incomplete generation pairs")
    compare(computed, oracle)
    print("Matched stale row counts, work and prefixes on all 720 pairs.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", type=Path)
    mode.add_argument("--check", type=Path)
    mode.add_argument("--case", type=Path)
    parser.add_argument("--workers", type=int, default=4, choices=range(1, 7))
    parser.add_argument("--oracle", type=Path)
    args = parser.parse_args()
    if args.case:
        case = read_json(args.case)
        if not isinstance(case, dict) or case.get("schema") != SCHEMA or not {
            "dataset", "seed", "start"
        } <= case.keys():
            parser.error("Expected a catch-up report")
        compare(run_catchup(case["dataset"], case["seed"], case["start"]), case)
        print("Matched all five targets and 15 older releases.")
        return
    if not args.oracle:
        parser.error("Supply --oracle from scripts/verify_catchup_cost.py")
    report = train(args.workers)
    check_costs(report, read_json(args.oracle))
    if args.write:
        with args.write.open("xb") as out:
            out.write(canonical_json(report) + b"\n")
    else:
        compare(read_json(args.check), report)
    print("Verified 240 states against PyTorch. Max difference", report["max_gap"])


if __name__ == "__main__":
    main()
