"""Confirm the static diversion objective on a second, pre-specified draw."""

import argparse
import json
import random
from pathlib import Path

from erasemap.divert import plan
from experiments.run_divert import test_plan
from scripts.heldout_z3 import generate

ROUND = 6731491
D = Path(__file__).resolve().parents[1] / "benchmark/route"


def tasks(randomness):
    rng = random.Random(int(randomness, 16) ^ 54321)
    cases = generate(randomness)
    # Further stress: dense arbitrary precedence digraphs plus ties and exclusions.
    for i in range(120):
        n = 3 + i % 5
        a, b = [], []
        for _ in range(10):
            j, k = rng.sample(range(n), 2)
            old, clean = [-1] * n, [-1] * n
            old[j], old[k], clean[j], clean[k] = 2, 3, 0, 1
            a.append(old)
            b.append(clean)
        a.extend([[rng.randrange(5) for _ in range(n)] for _ in range(2)])
        b.extend([[rng.randrange(5) for _ in range(n)] for _ in range(2)])
        cases.append(dict(id=f"graph-{i}", old=a, clean=b, k=1))
    for c in cases:
        costs = [rng.randrange(1, 101) for _ in c["old"]]
        for cap in [1, 2, 3]:
            yield c, cap, [1] * len(costs)
            yield c, cap, costs


def predict(seed):
    for c, cap, costs in tasks(seed):
        r = plan(c["old"], c["clean"], c["k"], capacity=cap, costs=costs)
        yield [c["id"], cap, costs, r]


def evaluate(seed, forecasts):
    totals = {}
    for (c, cap, costs), record in zip(tasks(seed), forecasts, strict=True):
        r = test_plan(c, cap, costs)
        if [c["id"], cap, costs, r] != record:
            raise ValueError("Prediction changed")
        kind = "dense" if c["id"].startswith("graph-") else "five"
        basis = "unit" if len(set(costs)) == 1 else "weighted"
        key = f"{kind}-{cap}-{basis}"
        t = totals.setdefault(
            key,
            dict(trials=0, mandatory=0, optional=0, optimal=0, total=0, direct=0, divert=0, peak=0),
        )
        t["trials"] += 1
        t["mandatory"] += r["cost"] - r["optional_cost"]
        t["optional"] += r["optional_cost"]
        t["optimal"] += r["cost"]
        t["total"] += sum(costs)
        t["direct"] += len(r["direct"])
        t["divert"] += len(r["divert"])
        t["peak"] = max(t["peak"], r["tested"])
    return totals


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", choices=["predict", "score", "check"])
    args = ap.parse_args()
    from scripts.verify_pulse import authenticate

    seed = authenticate(json.loads((D / "pulse.json").read_bytes()), ROUND)
    raw = D / "predictions.json"
    result = D / "result.json"
    if args.stage == "predict":
        with raw.open("x") as f:
            json.dump(list(predict(seed)), f, separators=(",", ":"))
            f.write("\n")
    else:
        results = evaluate(seed, json.loads(raw.read_bytes()))
        if args.stage == "check":
            if json.loads(result.read_bytes()) != results:
                raise ValueError("Score mismatch")
        else:
            with result.open("x") as f:
                json.dump(results, f, indent=2)
                f.write("\n")
        print(sum(v["trials"] for v in results.values()), "verified")
