"""Cross-check actual training traces and count optimizer steps on additional orders."""

from __future__ import annotations

import argparse
from collections.abc import Iterator
from dataclasses import asdict
from hashlib import sha256
from math import comb
from pathlib import Path
from typing import Any

from erasemap.neural_state import steps
from erasemap.proof_bundle import canonical_json
from erasemap.resilience_study import SCHEMA
from erasemap.stream_data import Data, load_data
from erasemap.stream_layout import LIMIT, POLICIES, place, select
from experiments.run_continuation import BASE, compare, read_json
from experiments.run_resilience import REPORT
from experiments.run_stream import DATASETS

BRUTE = BASE / "results/stream-layout-v1.json"


def validate_initial(data: Data, brute: list[dict[str, Any]]) -> int:
    paths = data.routes(data.arrivals(0))
    costs = {key: steps(len(samples)) for key, samples in data.parts.items()}
    keys = {(s, k) for s, path in enumerate(paths) for k in range(1, len(path))}
    expected: list[dict[str, Any]] = [
        {"budget": b, "checked": comb(len(keys), b)} for b in range(LIMIT + 1)
    ]
    for mode in ("nominal", "robust"):
        for b, plan in select(paths, costs, keys, mode == "robust").items():
            as_json = asdict(plan)
            as_json["layout"] = [list(x) for x in plan.layout]
            expected[b][mode] = as_json
    compare(expected, brute)
    return sum(x["checked"] for x in expected)


def extra_orders(data: Data) -> Iterator[tuple[int, ...]]:
    seen = {data.events(i) for i in range(8)}
    i = 0
    while len(seen) < 136:
        prefix = f"{SCHEMA}/{data.name}/{i}/".encode("ascii")
        def digest(owner: int, key: bytes = prefix) -> bytes:
            return sha256(key + str(owner).encode("ascii")).digest()

        order = tuple(sorted(data.owners, key=digest)[:5])
        i += 1
        if order not in seen:
            seen.add(order)
            yield order


def simulate(
    data: Data, order: tuple[int, ...], policy: str, fault: bool | tuple[bool, ...]
) -> list[dict[str, Any]]:
    # Model signed states by the exact input sequences they cover, without parameters.
    costs = {k: steps(len(rows)) for k, rows in data.parts.items()}
    arrivals = data.arrivals(0)
    paths = data.routes(arrivals)
    keys = {(s, k) for s, path in enumerate(paths) for k in range(1, len(path) + 1)}
    trace = []
    for turn, person in enumerate(order, 1):
        layout = place(paths, costs, keys, policy)
        stored = set(layout) | {(s, len(p)) for s, p in enumerate(paths) if p}
        lost = None
        damage = fault if isinstance(fault, bool) else fault[turn - 1]
        if damage:
            affected = [x for x in layout if (person, 1) in paths[x[0]][x[1]:]]
            lost = max(affected or layout)
        arrivals += data.arrivals(turn)
        active = tuple(b for b in arrivals if b[0] not in order[:turn])
        new = data.routes(active)
        reusable = {(s, k) for s, k in stored if paths[s][:k] == new[s][:k]}
        parity = policy.endswith("_xor")
        repaired = lost in reusable and parity
        if lost is not None and not parity:
            reusable.discard(lost)
        start = [max((k for j, k in reusable if j == s), default=0) for s in range(len(paths))]
        work = sum(costs[b] for s, path in enumerate(new) for b in path[start[s]:])
        trace.append(dict(
            start=start, steps=work, lost=list(lost) if lost else None, repaired=repaired,
            layout=[list(x) for x in sorted(stored)], slots=len(stored) + int(parity),
        ))
        keys = reusable | {
            (s, k) for s, path in enumerate(new) for k in range(start[s]+1, len(path)+1)
        }
        paths = new
    return trace


def summarize(totals: list[dict[str, int]]) -> dict[str, Any]:
    all_steps = {name: sum(t[name] for t in totals) for name in totals[0]}
    pairs = {}
    for name in all_steps:
        baseline = "planned_xor_fault" if name.endswith("_fault") else "planned_xor"
        changes = [t[name] - t[baseline] for t in totals]
        pairs[name] = dict(
            better=sum(x > 0 for x in changes),
            tied=changes.count(0),
            worse=sum(x < 0 for x in changes),
            worst=min(changes), best=max(changes),
        )
    return dict(orders=len(totals), total_steps=all_steps, planned_xor_vs=pairs)


def evaluate(name: str, trained: dict[str, Any], brute: list[dict[str, Any]]) -> dict[str, Any]:
    data = load_data(name)
    checked = validate_initial(data, brute)
    cases = [c for c in trained["cases"] if c["dataset"] == name]
    if len(cases) != 24:
        raise ValueError("Missing observed series")
    fixed = read_json(BASE / "results/stream-v1.json")["cases"]
    baselines = {(c["seed"], c["start"]): c for c in fixed if c["dataset"] == name}
    observed = []
    extra: list[dict[str, Any]] = []
    for start, order in enumerate([*(data.events(i) for i in range(8)), *extra_orders(data)]):
        totals = {}
        for policy in POLICIES:
            for fault in (False, True):
                method = policy + ("_fault" if fault else "")
                trace = simulate(data, order, policy, fault)
                totals[method] = sum(t["steps"] for t in trace)
                if start >= 8:
                    continue
                selected = [c for c in cases if c["start"] == start]
                if sorted(c["seed"] for c in selected) != [17, 41, 83]:
                    raise ValueError("Wrong seed set")
                for case in selected:
                    if not case["passed"]:
                        raise ValueError("Incomplete training run")
                    for want, row in zip(trace, case["rounds"], strict=True):
                        got = row["methods"][method]
                        compare(want, {k: got[k] for k in want})
                        if policy == "fixed":
                            serial = baselines[case["seed"], start]["rounds"][row["round"]-1]
                            prev = serial["methods"]["fault" if fault else "bounded"]
                            compare(prev["steps"], got["steps"])
                            compare(prev["prefixes"], got["start"])
        for policy in ("planned_xor", "fixed_xor"):
            if totals[policy] != totals[policy + "_fault"]:
                raise ValueError("Fault changed parity replay work")
        if start < 8:
            observed.append(totals)
        else:
            extra.append(dict(order=list(order), totals=totals))
    return dict(
        layouts_checked=checked,
        observed_unique_orders=summarize(observed),
        simulated=summarize([row["totals"] for row in extra]), extra=extra,
    )


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", type=Path)
    mode.add_argument("--write", type=Path)
    cli.add_argument("--enumeration", type=Path, default=BRUTE)
    args = cli.parse_args()
    brute = read_json(args.enumeration)
    trained = read_json(REPORT)
    report = {key: evaluate(key, trained, brute[key]) for key in DATASETS}
    if args.write:
        with args.write.open("xb") as out:
            out.write(canonical_json(report) + b"\n")
    else:
        compare(read_json(args.check), report)
    for key, results in report.items():
        print(key, results["layouts_checked"], "layouts and", results["simulated"]["orders"],
              "additional orders checked.")


if __name__ == "__main__":
    main()
