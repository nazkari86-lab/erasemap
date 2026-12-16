"""What if only the cheapest prefix is kept at each set? A controlled ablation."""

import json
from itertools import combinations

from experiments.prospective77 import D, cases


def collapsed(case):
    """Keep the touched query IDs of ONE cheapest prefix, tie-break lexicographically."""
    old, clean, k = case["old"], case["clean"], case["k"]
    n = len(old[0])
    columns = [j for j in range(n) if any(a[j] != b[j] for a, b in zip(old, clean, strict=True))]

    def winner(v):
        return {j for j in sorted(range(n), key=lambda j: (-v[j], j))[:k]}

    origin = list(map(winner, old))
    best = {(): (0, (), set())}
    for size in range(1, len(columns) + 1):
        for key in combinations(columns, size):
            bad = {
                i
                for i, (x, y) in enumerate(zip(old, clean, strict=True))
                if winner([y[j] if j in key else x[j] for j in range(n)]) != origin[i]
            }
            candidates = []
            for m in range(1, min(size, case["capacity"]) + 1):
                for group in combinations(key, m):
                    _, order, hist = best[tuple(i for i in key if i not in group)]
                    touched = hist | bad
                    c = sum(case["costs"][i] for i in touched)
                    candidates.append((c, order + (group,), touched))
            best[key] = min(candidates, key=lambda x: x[:2])
    return best[tuple(columns)][0]


def analyze():
    forecast = json.loads((D / "forecast.json").read_bytes())
    for start, end in ((0, 180), (180, 300)):
        rows = []
        for c, (_, p) in zip(cases()[start:end], forecast[start:end], strict=True):
            cost = collapsed(c)
            if cost < p["cost"]:
                raise ValueError("Better than recorded optimum")
            rows.append((cost, p["cost"]))
        print(
            start,
            end,
            "worse",
            sum(x > y for x, y in rows),
            "costs",
            sum(x for x, _ in rows),
            sum(y for _, y in rows),
        )
    return rows


if __name__ == "__main__":
    analyze()
