"""Exploratory mixed-fault costs. Evaluate every binary failure schedule, no sampling."""

from __future__ import annotations

import argparse
from itertools import product
from math import comb
from pathlib import Path
from typing import Any

from erasemap.proof_bundle import canonical_json
from erasemap.stream_data import ROUNDS, load_data
from erasemap.stream_layout import POLICIES
from experiments.resilience_cost import extra_orders, simulate
from experiments.run_continuation import compare, read_json
from experiments.run_stream import DATASETS


def evaluate(name: str) -> dict[str, Any]:
    data = load_data(name)
    orders = list(extra_orders(data))
    sums = {p: [0] * (ROUNDS + 1) for p in POLICIES}
    for order in orders:
        for p in POLICIES:
            for mask in product((False, True), repeat=ROUNDS):
                trace = simulate(data, order, p, mask)
                sums[p][sum(mask)] += sum(step["steps"] for step in trace)

    for p in ("fixed_xor", "planned_xor"):
        if any(x != comb(ROUNDS, k) * sums[p][0] for k, x in enumerate(sums[p])):
            raise ValueError("Mixed failures changed parity replay")
    weighted = {}
    for i in range(101):
        costs = {
            p: sum(total * i**k * (100-i)**(ROUNDS-k) for k, total in enumerate(totals))
            for p, totals in sums.items()
        }
        weighted[str(i)] = dict(
            best=[p for p, c in costs.items() if c == min(costs.values())],
            numerator=costs,
        )
    return dict(
        orders=len(orders), masks_per_order=2**ROUNDS,
        denominator_for_mean=len(orders) * 100**ROUNDS, steps_by_failure_count=sums,
        by_percent=weighted,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", type=Path)
    mode.add_argument("--check", type=Path)
    args = parser.parse_args()
    result = {d: evaluate(d) for d in DATASETS}
    if args.write:
        with args.write.open("xb") as f:
            f.write(canonical_json(result) + b"\n")
    else:
        compare(read_json(args.check), result)
    for name, values in result.items():
        last = None
        for i, row in values["by_percent"].items():
            if last != row["best"]:
                print(name, "from", i, "%", row["best"])
                last = row["best"]


if __name__ == "__main__":
    main()
