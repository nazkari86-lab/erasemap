"""Compare both planners on one fixed signed draw, with a separate ranking oracle."""

import argparse
import json
import random
from collections import Counter
from pathlib import Path

from erasemap.divert import plan
from erasemap.frontier import plan_frontier
from experiments.run_divert import by_states
from scripts.blind77 import generate, verify
from scripts.verify_pulse import authenticate

ROUND = 6731592
D = Path(__file__).resolve().parents[1] / "benchmark/confirm77"


def extra(seed):
    # Strict endpoint-stable k=2 queries with a non-rectangular 3-edge pattern.
    rng = random.Random(int(seed, 16) + 77)
    for i in range(120):
        n = 4 + i % 3
        a, b = [], []
        for _ in range(4 + i % 5):
            p, q, r, s = rng.sample(range(n), 4)
            x, y = [0] * n, [0] * n
            x[p], x[q], x[r], x[s] = 5, 7, 9, 9
            y[p], y[q], y[r], y[s] = 1, 1, 4, 6
            if rng.randrange(2):
                x, y = y, x
            a.append(x)
            b.append(y)
        yield dict(old=a, clean=b, k=2, capacity=1 + i % 2, costs=[rng.randint(1, 17) for _ in a])


def cases():
    pulse = json.loads((D / "pulse.json").read_bytes())
    seed = authenticate(pulse, ROUND)
    return generate(seed) + list(extra(seed))


def predict():
    return [[solver(**c) for solver in (plan, plan_frontier)] for c in cases()]


def check(pred):
    counts = [Counter(), Counter()]
    for i, (c, (a, b)) in enumerate(zip(cases(), pred, strict=True)):
        tally = counts[int(i >= 180)]
        expected = by_states(c, c["capacity"], c["costs"])
        for result in (a, b):
            if result["cost"] != expected:
                raise ValueError("Disagreement with subset oracle")
            verify(c, result)
        tally.update(
            cases=1,
            total=sum(c["costs"]),
            cost=expected,
            positive=int(expected > 0),
            optional=int(a["optional_cost"] > 0),
            history=int(b["width"] > 0),
            states=b["states"],
            transitions=b["tested"],
            rejected=len(b["divert"]),
        )
    return counts


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["predict", "score", "check"])
    args = ap.parse_args()
    forecasts = D / "forecast.json"
    report = D / "summary.json"
    if args.mode == "predict":
        with forecasts.open("x") as f:
            json.dump(predict(), f, separators=(",", ":"))
            f.write("\n")
    else:
        data = json.loads(forecasts.read_bytes())
        if data != predict():
            raise ValueError("Changed forecasts")
        summary = check(data)
        if args.mode == "score":
            with report.open("x") as f:
                json.dump(summary, f, indent=2)
                f.write("\n")
        elif json.loads(report.read_bytes()) != summary:
            raise ValueError("Changed results")
        print(summary)
