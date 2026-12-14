"""Reproduce the restricted replay study without installing PyTorch."""

from __future__ import annotations

import argparse
import gzip
import json
import math
import re
from concurrent.futures import ProcessPoolExecutor, as_completed
from hashlib import sha256
from pathlib import Path
from typing import Any

from erasemap.continuation import ATOL
from erasemap.neural_replay import Ensemble
from erasemap.neural_state import SEEDS
from erasemap.proof_bundle import canonical_json
from erasemap.restricted_study import SCHEMA, audit
from erasemap.stream_data import ROUNDS
from experiments.run_continuation import BASE, compare, read_json
from experiments.run_stream import DATASETS, ORACLE, verify_round

PROTOCOL = BASE / "restricted-v1.json"
REPORT = BASE / "results/restricted-v1.json"


def verify(
    name: str, seed: int, start: int, truth: list[dict[str, Any]]
) -> tuple[dict[str, Any], float]:
    gaps: list[float] = []

    def check(info: dict[str, Any], model: Ensemble) -> None:
        gaps.append(verify_round(info, model, truth[len(gaps)]))

    case = audit(name, seed, start, check)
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
    historical = read_json(BASE / "results/catchup-v1.json")
    pairs = [(c, p) for c in report["cases"] for p in c["pairs"]]
    facts = ("source", "target", "seq_rows", "seq_forbidden", "direct_rows",
             "direct_forbidden", "full_rows", "eligible_used", "revoked_files")
    computed = [
        dict(dataset=c["dataset"], seed=c["seed"], start=c["start"],
             **{k: p[k] for k in facts})
        for c, p in pairs
    ]
    if len(computed) != 720:
        raise ValueError("Incomplete generation pairs")
    compare(computed, oracle)
    actual = [[c["dataset"], c["seed"], c["start"], p["source"], p["target"],
               p["steps"], p["sequence_steps"], p["full_rows"]] for c, p in pairs]
    saved = [[c["dataset"], c["seed"], c["start"], p["source"], r["round"],
              p["steps"], p["replay_steps"], r["training_rows"]]
             for c in historical["cases"] for r in c["rounds"] for p in r["sources"]]
    compare(actual, saved)
    print("Matched file access and steps on 720 pairs.")


def portable(report: dict[str, Any]) -> dict[str, Any]:
    """Compare traces across runtimes *after* local exact and numerical verification."""
    gap = report["max_gap"]
    if type(gap) is not float or not math.isfinite(gap) or not 0 <= gap <= ATOL:
        raise ValueError("Unverified numerical reference")
    cases = []
    for case in report["cases"]:
        targets: dict[int, str] = {}
        pairs = []
        for p in case["pairs"]:
            digest = p["fingerprint"]
            if (not re.fullmatch("[0-9a-f]{64}", digest)
                    or targets.setdefault(p["target"], digest) != digest):
                raise ValueError("Inconsistent local state across source versions")
            pairs.append({k: v for k, v in p.items() if k != "fingerprint"})
        cases.append({**case, "pairs": pairs})
    return {**report, "cases": cases, "max_gap": ATOL}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", type=Path)
    mode.add_argument("--check", type=Path)
    parser.add_argument("--workers", type=int, default=4, choices=range(1, 7))
    parser.add_argument("--oracle", type=Path)
    args = parser.parse_args()
    if not args.oracle:
        parser.error("Supply --oracle from scripts/verify_replay_access.py")
    report = train(args.workers)
    check_costs(report, read_json(args.oracle))
    portable(report)
    if args.write:
        with args.write.open("xb") as out:
            out.write(canonical_json(report) + b"\n")
    else:
        compare(portable(read_json(args.check)), portable(report))
    print("Verified 240 states against PyTorch. Max difference", report["max_gap"])


if __name__ == "__main__":
    main()
