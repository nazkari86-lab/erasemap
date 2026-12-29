"""Check all six placement profiles using only integer arithmetic. No project imports."""

import json
import random
from bisect import bisect_left
from collections import Counter
from hashlib import sha256
from math import prod
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "benchmark"


def check(ok):
    if not ok:
        raise ValueError("Inconsistent checkpoint report")


def read(file):
    return json.loads((ROOT / file).read_bytes())


def first_times(labels, lengths, seed):
    first = {}
    for g in range(2):
        pool = []
        for topic in range(77):
            rows = [i for i, x in enumerate(labels) if x == topic]
            rows.sort(key=lambda i: sha256(f"{seed}/{i}".encode()).digest())
            split = len(rows) // 5
            pool.extend(rows[:split] if g else rows[split:])
        rng = random.Random(10 * (seed + g))
        rng.shuffle(pool)
        pool.sort(key=lengths.__getitem__)
        starts = list(range(0, len(pool), 32))
        rng.shuffle(starts)
        for j, p in enumerate(starts):
            for i in pool[p : p + 32]:
                first[i] = j + 504 * g
    check(set(first) == set(range(10003)))
    return first


def reference(hist):
    # Each cell partitions *request times*, not the storage slots or score lines.
    # First segment has anchor zero. No convex-hull recurrence is used.
    keys = [i for i, n in enumerate(hist) if n or not i]
    counts = [0]
    for t in keys:
        counts.append(counts[-1] + hist[t])
    best = [0] * len(counts)
    result = [0]
    for _ in range(19):
        best = [0] + [
            max(best[i] + keys[i] * (counts[j] - counts[i]) for i in range(j))
            for j in range(1, len(counts))
        ]
        result.append(best[-1])
    return result


def verify(row, first, labels):
    by_class = [sorted(first[i] for i, c in enumerate(labels) if c == k) for k in range(77)]
    if row["mode"] == "topics":
        survival = [prod(len(v) - bisect_left(v, t) for v in by_class) for t in range(629)]
        dist = [survival[t] - survival[t + 1] for t in range(628)]
    else:
        counts = Counter(first.values())
        dist = [counts[i] for i in range(628)]
    check(dist == row["first"] and sum(dist) == row["choices"])
    opt = reference(dist)

    def score(p):
        return sum(n * max([0] + [x for x in p if x <= i]) for i, n in enumerate(dist))

    saved = row["saved"]
    grid = [*range(32, 481, 32), 504, 536, 568, 600]
    check(saved["grid"] == score(grid) and saved["old"] == score([504]))
    check(saved["all"] == sum(i * w for i, w in enumerate(dist)))
    for points, field, k in [
        ("best_single", "best_single", 1),
        ("optimized", "optimized", 19),
        ("protected", "one_server_down", 9),
    ]:
        p = row[points]
        check(len(set(p)) == len(p) == k and score(p) == opt[k] == saved[field])
    layout = row["resilient"]
    check(all(len(set(s)) == len(s) <= b for s, b in zip(layout, [10, 5, 4], strict=True)))
    for lost in range(3):
        left = [v for i, server in enumerate(layout) if i != lost for v in server]
        check(set(row["protected"]) <= set(left))
        check(score(left) == opt[9])
    check(row["late"] == sum(dist[504:]) and row["no_grid_checkpoint"] == sum(dist[:32]))
    check({k: round(628 - v / sum(dist), 8) for k, v in saved.items()} == row["expected_replay"])


if __name__ == "__main__":
    labels = read("bank77/source.json")["train_labels"]
    lengths = read("bank77/lengths.json")
    reports = read("random77/layout.json")
    check(
        len(reports) == 6
        and {(r["seed"], r["mode"]) for r in reports}
        == {(s, m) for s in [13, 37, 71] for m in ["single", "topics"]}
    )
    for row in reports:
        verify(row, first_times(labels, lengths, row["seed"]), labels)
        print(row["seed"], row["mode"], "verified")
