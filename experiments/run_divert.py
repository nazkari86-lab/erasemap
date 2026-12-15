"""Counterfactual check of the new planning objective on already revealed cases."""

import argparse
import json
from collections import Counter
from itertools import combinations
from pathlib import Path

from erasemap.divert import plan
from erasemap.publication import schedule

D = Path(__file__).resolve().parents[1] / "benchmark"


def by_states(case, cap, costs):
    """No rank-edge logic. Walk all column subsets and all valid adjacent writes."""
    a, b, k = (case[key] for key in ["old", "clean", "k"])
    n = len(a[0])
    cols = [j for j in range(n) if any(x[j] != y[j] for x, y in zip(a, b, strict=True))]
    flags = {j: 1 << i for i, j in enumerate(cols)}

    def answer(row):
        return set(sorted(range(n), key=lambda i: -row[i])[:k])

    invalid = []
    for state in range(1 << len(cols)):
        bad = 0
        for i, (x, y) in enumerate(zip(a, b, strict=True)):
            row = [y[j] if flags.get(j, 0) & state else x[j] for j in range(n)]
            if answer(row) != answer(x):
                bad |= 1 << i
        invalid.append(bad)
    # A path may ignore any fixed set of rows. Store all nondominated ignored sets.
    labels = [{0}]
    for state in range(1, len(invalid)):
        candidates = set()
        bits = [1 << i for i in range(len(cols)) if state & (1 << i)]
        for size in range(1, min(cap, len(bits)) + 1):
            for group in combinations(bits, size):
                candidates.update(s | invalid[state] for s in labels[state ^ sum(group)])
        labels.append({s for s in candidates if not any(t != s and t & s == t for t in candidates)})
    return min(sum(c for i, c in enumerate(costs) if covered & (1 << i)) for covered in labels[-1])


def test_plan(case, cap, costs):
    a, b, k = (case[key] for key in ["old", "clean", "k"])
    result = plan(a, b, k, capacity=cap, costs=costs)
    expected = by_states(case, cap, costs)
    groups = result["groups"]
    if (
        result["cost"] != expected
        or any(len(g) > cap for g in groups)
        or sum(costs[i] for i in result["divert"]) != expected
    ):
        raise ValueError("Objective mismatch")
    for i in result["direct"]:
        row = a[i].copy()

        def top(row):
            return set(sorted(range(len(row)), key=row.__getitem__, reverse=True)[:k])

        for group in groups:
            for j in group:
                row[j] = b[i][j]
            if top(row) != top(a[i]):
                raise ValueError("Unsafe direct query")
    return result


def run():
    cases = json.loads((D / "beacon/cases.json").read_text())
    out = []
    for cap in (1, 2, 3):
        for weighted in (False, True):
            totals = Counter()
            for case in cases:
                costs = [1 + i % 5 if weighted else 1 for i in range(len(case["old"]))]
                res = test_plan(case, cap, costs)
                base = schedule(case["old"], case["clean"], case["k"])
                totals.update(
                    cases=1,
                    base_all=sum(costs),
                    mandatory=res["cost"] - res["optional_cost"],
                    risk_only=sum(costs[i] for i in base["vulnerable"]),
                    optional=res["optional_cost"],
                    optimal=res["cost"],
                    direct=len(res["direct"]),
                    divert=len(res["divert"]),
                    popped=res["tested"],
                )
            out.append(dict(capacity=cap, weighted=weighted, **totals))
    return out


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--check", action="store_true")
    result = run()
    path = D / "results/divert.json"
    if p.parse_args().check:
        if result != json.loads(path.read_text()):
            raise SystemExit("Disagreement")
    else:
        with path.open("x") as f:
            json.dump(result, f, indent=2)
            f.write("\n")
    print(result)
