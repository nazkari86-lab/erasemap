"""Prospective stress test conditional on a constructed family of preferences."""

import argparse
import json
import random
from collections import Counter
from itertools import permutations
from pathlib import Path

from erasemap.frontier import plan_frontier
from experiments.forget_history import collapsed
from scripts.blind77 import verify
from scripts.verify_pulse import authenticate

ROUND = 6731617
D = Path(__file__).resolve().parents[1] / "benchmark/history"
OLD = [[5, 7, 9, 9], [8, 9, 0, 7], [9, 8, 7, 0], [9, 7, 9, 7]]
NEW = [[1, 1, 4, 6], [8, 4, 0, 1], [4, 8, 1, 0], [4, 2, 4, 2]]


def draw():
    rng = random.Random(int(authenticate(json.loads((D / "pulse.json").read_bytes()), ROUND), 16))
    for _ in range(240):
        order = rng.sample(range(4), 4)
        weights = [rng.randint(1, 17) for _ in range(4)]
        a, b = [[[row[i] for i in order] for row in matrix] for matrix in (OLD, NEW)]
        yield dict(old=a, clean=b, costs=weights, k=2, capacity=1)


def brute(case):
    def answer(x):
        return frozenset(sorted(range(4), key=lambda i: (-x[i], i))[:2])

    def price(order):
        total = 0
        for x, y, cost in zip(case["old"], case["clean"], case["costs"], strict=True):
            current = x[:]
            for j in order:
                current[j] = y[j]
                if answer(current) != answer(x):
                    total += cost
                    break
        return total

    return min(map(price, permutations(range(4))))


def check(cases, pred):
    tally = Counter()
    for case, (p, reduced) in zip(cases, pred, strict=True):
        optimum = brute(case)
        if optimum != p["cost"] or reduced < optimum:
            raise ValueError("Optimum mismatch")
        verify(case, p)
        tally.update(cases=1, worse=int(reduced > optimum), cost=optimum, reduced=reduced)
        tally["max_gap"] = max(tally["max_gap"], reduced - optimum)
    return dict(tally)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["predict", "score", "check"])
    args = ap.parse_args()
    cases = list(draw())
    data = [[plan_frontier(**c), collapsed(c)] for c in cases]
    pred = D / "forecast.json"
    report = D / "summary.json"
    if args.mode == "predict":
        with pred.open("x") as f:
            json.dump(data, f, separators=(",", ":"))
            f.write("\n")
    else:
        if json.loads(pred.read_bytes()) != data:
            raise ValueError("Changed forecasts")
        result = check(cases, data)
        if args.mode == "score":
            with report.open("x") as f:
                json.dump(result, f, indent=2)
                f.write("\n")
        if json.loads(report.read_bytes()) != result:
            raise ValueError("Changed summary")
        print(result)
