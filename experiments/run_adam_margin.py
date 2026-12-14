"""Recompute scalar coverage bounds and calibrated Adam probe gaps without a network."""

from __future__ import annotations

import argparse
import gzip
import json
from hashlib import sha256
from pathlib import Path
from typing import Any

from erasemap.adam_margin import TARGET, measure
from erasemap.adam_study import Adam
from experiments.run_adam import BASE, LOCK, ORACLE, PROTOCOL, compare, read_json

PLAN = BASE / "adam-margin-v1.json"
HASH = "8f5ab0ac1a0321ad5e7e5b09c35880b0e701ef1ea6d83ac99be68847efcead05"


def run() -> dict[str, Any]:
    spec = read_json(PLAN)
    if (
        sha256(PLAN.read_bytes()).hexdigest() != HASH
        or sha256(PROTOCOL.read_bytes()).hexdigest() != LOCK
        or spec["source"] != LOCK
        or spec["target"] != TARGET
    ):
        raise ValueError("Wrong protocol")
    truth = json.loads(gzip.decompress(ORACLE.read_bytes()))
    rows = truth["cases"]
    cases = read_json(BASE / "results" / "adam-v1.json")["cases"]
    if len(cases) != 132 or len({(v["dataset"], v["seed"], v["owner"]) for v in cases}) != 132:
        raise ValueError("Missing cases")
    results = []
    for case, row in zip(cases, rows, strict=True):
        keys = ("dataset", "seed", "owner", "shard")
        meta = {k: row[k] for k in keys}
        compare({k: case[k] for k in keys}, meta)
        state = Adam(*(tuple(row[k]) for k in ("weights", "first", "second")), row["steps"])
        results.append(dict(**meta, levels=[measure(state, rho) for rho in spec["levels"]]))
    summary = []
    for j, rho in enumerate(spec["levels"]):
        scores = [x["levels"][j] for x in results]
        totals = {
            k: sum(s[k] for s in scores)
            for k in ("positive", "skipped", "fixed", "median", "scalar_upper", "calibrated")
        }
        summary.append(
            dict(
                rho=rho,
                **totals,
                beat_scalar_bound=sum(s["calibrated"] > s["scalar_upper"] for s in scores),
                max_error=max(s["max_numeric_error"] for s in scores),
            )
        )
    return dict(schema=spec["schema"], protocol=HASH, summary=summary, cases=results)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    dest = parser.add_mutually_exclusive_group(required=True)
    dest.add_argument("--check", type=Path)
    dest.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = run()
    if args.check:
        compare(report, read_json(args.check))
    else:
        with args.output.open("x", encoding="utf-8") as f:
            json.dump(report, f, allow_nan=False, separators=(",", ":"))
            f.write("\n")
    print(json.dumps(report["summary"], indent=2))


if __name__ == "__main__":
    main()
