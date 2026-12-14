"""Serial paired timings. Recheck deterministic work separately from elapsed time."""

from __future__ import annotations

import argparse
import json
import platform
from hashlib import sha256
from itertools import product
from pathlib import Path
from statistics import median
from typing import Any

from erasemap.proof_bundle import canonical_json
from erasemap.resilient_replay import PACK
from erasemap.restricted_replay import ROW
from erasemap.restricted_study import METHODS, ORDERS, SCHEMA, timed_case
from experiments.run_continuation import BASE, compare, read_json
from experiments.run_restricted import PROTOCOL, REPORT, portable

CLOCK = BASE / "results/restricted-time-v1.json"
Record = dict[str, Any]


def scenarios() -> list[tuple[str, int, int]]:
    def key(case: tuple[str, int, int]) -> bytes:
        name, start, source = case
        return sha256(f"{name}/{start}/{source}".encode()).digest()
    return sorted(product(("emg", "har"), range(2), range(5)), key=key)


def validate(case: Record, pair: Record, full: int) -> None:
    compare(pair, case["access"])
    for group, order in zip([case["warmup"], *case["samples"]],
                            [tuple(range(4)), *ORDERS], strict=True):
        for row, index in zip(group, order, strict=True):
            method = METHODS[index]
            seq, scratch = method == "sequential", method == "full"
            count = (pair["full_rows"] if scratch else
                     pair["seq_rows"] if seq else pair["direct_rows"])
            files = (0 if scratch else pair["eligible_used"] if method == "restricted"
                     else pair["payloads"])
            for field in ("ns", "cpu_ns"):
                if type(row[field]) is not int or not 0 < row[field] < 2**53:
                    raise ValueError("Invalid time")
            compare(dict(method=method, steps=full if scratch else
                         pair["sequence_steps"] if seq else pair["steps"],
                         forbidden_rows=pair["seq_forbidden"] if seq else 0,
                         block_bytes=count * ROW.size, state_bytes=files * PACK.size,
                         files=files, fingerprint=pair["fingerprint"]),
                    {k: v for k, v in row.items() if k not in ("ns", "cpu_ns")})


def inputs(audit: Path = REPORT) -> Record:
    return dict(schema=SCHEMA, protocol=sha256(PROTOCOL.read_bytes()).hexdigest(),
                audit=sha256(audit.read_bytes()).hexdigest())


def check(report: Record, audit: Path = REPORT) -> None:
    compare(inputs(audit), {k: v for k, v in report.items() if k not in ("environment", "cases")})
    env = report["environment"]
    if (set(env) != {"python", "os", "machine", "implementation"}
            or not all(type(x) is str and x for x in env.values())):
        raise ValueError("Missing run environment")
    local = read_json(audit)
    compare(portable(read_json(REPORT)), portable(local))
    pairs = {(c["dataset"], c["start"], p["source"]): p
             for c in local["cases"] if c["seed"] == 17
             for p in c["pairs"] if p["target"] == 5}
    costs = {(c["dataset"], c["start"]): c["rounds"][-1]["steps"]
             for c in read_json(BASE / "results/catchup-v1.json")["cases"] if c["seed"] == 17}
    for key, case in zip(scenarios(), report["cases"], strict=True):
        dataset, start, source = key
        compare(dict(dataset=dataset, seed=17, start=start, source=source, target=5),
                {k: v for k, v in case.items() if k not in ("access", "warmup", "samples")})
        validate(case, pairs[key], costs[dataset, start])


def stats(group: list[Record], clock: str) -> Record:
    def times(method: str) -> list[float]:
        return [median(row[clock] for trial in c["samples"] for row in trial
                       if row["method"] == method) for c in group]

    out = {}
    direct = times("restricted")
    for method in METHODS:
        values = times(method)
        paired = list(zip(direct, values, strict=True))
        out[method] = dict(sum_ms=sum(values) / 1e6, ratio=sum(values) / sum(direct),
                           paired_median=median(b / a for a, b in paired),
                           restricted_wins=sum(a < b for a, b in paired),
                           ties=sum(a == b for a, b in paired),
                           restricted_losses=sum(a > b for a, b in paired))
    return out


def summarize(report: Record, audit: Path = REPORT) -> Record:
    check(report, audit)
    data = report["cases"]
    return dict(elapsed=stats(data, "ns"), cpu=stats(data, "cpu_ns"),
                datasets={d: stats([c for c in data if c["dataset"] == d], "ns")
                          for d in ("emg", "har")},
                lag={str(i): stats([c for c in data if c["source"] == 5 - i], "ns")
                     for i in range(1, 6)})


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", type=Path)
    mode.add_argument("--check", type=Path)
    cli.add_argument("--audit", type=Path, default=REPORT)
    args = cli.parse_args()
    if args.check:
        result = read_json(args.check)
    else:
        result = inputs(args.audit)
        result["environment"] = dict(
            python=platform.python_version(), os=platform.platform(),
            machine=platform.machine(), implementation=platform.python_implementation(),
        )
        result["cases"] = []
        for i, (name, start, source) in enumerate(scenarios(), 1):
            result["cases"].append(timed_case(name, 17, start, source))
            print(i, "/ 20", name, start, source, flush=True)
    table = summarize(result, args.audit)
    if args.write:
        with args.write.open("xb") as out:
            out.write(canonical_json(result) + b"\n")
    print(json.dumps(table, indent=2))


if __name__ == "__main__":
    main()
