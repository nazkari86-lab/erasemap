"""Verify exact model transitions under delayed data, stale restores and damaged archives."""

from __future__ import annotations

import argparse
import gzip
import json
from concurrent.futures import ProcessPoolExecutor, as_completed
from hashlib import sha256
from pathlib import Path
from typing import Any

from erasemap.continuation import ATOL
from erasemap.neural_replay import Ensemble
from erasemap.neural_state import SEEDS, distance
from erasemap.proof_bundle import canonical_json
from erasemap.stream_data import ROUNDS
from erasemap.stream_study import SCHEMA, run_stream
from experiments.run_continuation import BASE, compare, read_json

PROTOCOL = BASE / "stream-v1.json"
ORACLE = BASE / "results" / "stream-torch-v1.json.gz"
DATASETS = ("emg", "har")


def verify_round(info: dict[str, Any], models: Ensemble, row: dict[str, Any]) -> float:
    compare(info, {k: v for k, v in row.items() if k not in ("weights", "velocity")})
    maximum = 0.0
    for key in ("weights", "velocity"):
        observed = tuple(x for m in models for x in getattr(m, key))
        expected = tuple(row[key])
        if any(type(x) is not float for x in expected):
            raise ValueError("Non-floating reference state")
        maximum = max(maximum, distance(observed, expected))
    if maximum > ATOL:
        raise ValueError("Reference parameters differ")
    return maximum


def verified(
    name: str, seed: int, start: int, truth: list[dict[str, Any]]
) -> tuple[dict[str, Any], float]:
    if len(truth) != ROUNDS:
        raise ValueError("Incomplete numerical reference")
    errors: list[float] = []

    def check(info: dict[str, Any], model: Ensemble) -> None:
        errors.append(verify_round(info, model, truth[len(errors)]))

    data = run_stream(name, seed, start, check)
    if not data["passed"] or len(errors) != ROUNDS:
        raise ValueError("Incorrect or incomplete replay")
    return data, max(errors)


def summary(trials: list[dict[str, Any]]) -> dict[str, Any]:
    rows = [row for case in trials for row in case["rounds"]]
    result: dict[str, Any] = dict(
        sequences=len(trials),
        complete=sum(x["passed"] for x in trials),
        rounds=len(rows),
        test_rows=trials[0]["test_rows"],
        correct_range=[op(row["correct"] for row in rows) for op in (min, max)],
        rejected_rollbacks=sum(row["rollback_rejected"] for row in rows),
        suppressed_rows=sum(row["blocked"] for row in rows),
        full_steps=sum(row["steps"] for row in rows),
    )
    for name in ("all", "shards", "bounded", "fault"):
        methods = [r["methods"][name] for r in rows]
        result[name] = dict(
            exact=sum(r["exact"] for r in methods),
            changed=sum(r["changed"] > 0 for r in methods),
            extra_rows=sum(r["rows"] for r in methods),
            total_steps=sum(r["steps"] for r in methods),
            max_files=max(r["saved_files"] for r in methods),
        )
    result["fault_extra_work"] = sum(
        r["methods"]["fault"]["steps"] > r["methods"]["bounded"]["steps"] for r in rows
    )
    for name in ("stale", "delayed"):
        records = [r[name] for r in rows]
        result[name] = dict(
            rounds_with_rows=sum(r["rows"] > 0 for r in records),
            no_class_change_despite_rows=sum(
                r["rows"] > 0 and r["changed"] == 0 for r in records
            ),
            rounds_with_class_change=sum(r["changed"] > 0 for r in records),
            affected_sequences=sum(
                any(r[name]["rows"] > 0 for r in trial["rounds"]) for trial in trials
            ),
            exact=sum(r["exact"] for r in records),
            max_changes=max(r["changed"] for r in records),
        )
    return result


def run(oracle: Path, workers: int) -> dict[str, Any]:
    raw = oracle.read_bytes()
    if oracle.suffix == ".gz":
        raw = gzip.decompress(raw)
    ref = json.loads(raw)
    keys = [(d, s, i) for d in DATASETS for s in SEEDS for i in range(8)]
    if ref["schema"] != SCHEMA or len(ref["cases"]) != len(keys) * ROUNDS:
        raise ValueError("Unexpected numerical reference")
    reports = {}
    with ProcessPoolExecutor(max_workers=workers) as pool:
        jobs = {
            pool.submit(verified, *key, ref["cases"][i * ROUNDS:(i + 1) * ROUNDS]): key
            for i, key in enumerate(keys)
        }
        for job in as_completed(jobs):
            reports[jobs[job]] = job.result()
            print(len(reports), "/", len(keys), jobs[job], flush=True)
    cases = [reports[key][0] for key in keys]
    return dict(
        schema=SCHEMA, protocol=sha256(PROTOCOL.read_bytes()).hexdigest(),
        oracle=sha256(raw).hexdigest(), torch=ref["torch_version"],
        max_gap=max(r[1] for r in reports.values()),
        results={d: summary([c for c in cases if c["dataset"] == d]) for d in DATASETS},
        cases=cases,
    )


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", type=Path)
    mode.add_argument("--check", type=Path)
    mode.add_argument("--reference", type=Path)
    mode.add_argument("--case", type=Path)
    cli.add_argument("--workers", type=int, choices=range(1, 7), default=3)
    args = cli.parse_args()
    if args.case:
        actual = read_json(args.case)
        if not isinstance(actual, dict) or actual.get("schema") != SCHEMA or not {
            "dataset", "seed", "start"
        } <= actual.keys():
            cli.error("Expected an EraSeMap five-round report")
        expected = run_stream(actual["dataset"], actual["seed"], actual["start"])
        compare(expected, actual)
        print("Matched all five rounds with current code and public inputs.")
        return
    report = run(args.reference or ORACLE, args.workers)
    if args.write:
        with args.write.open("xb") as out:
            out.write(canonical_json(report) + b"\n")
    elif args.reference:
        compare(read_json(BASE / "results/stream-v1.json")["cases"], report["cases"])
    else:
        compare(read_json(args.check), report)
    print("Verified 240 stream rounds. Maximum absolute state gap", report["max_gap"])
    for key, values in report["results"].items():
        print(key, values)


if __name__ == "__main__":
    main()
