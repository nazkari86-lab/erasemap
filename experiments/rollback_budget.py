"""Compute the distribution of first affected steps. No neural training here."""

import argparse
import json
import random
from collections import Counter
from math import prod

from erasemap.rollback import optimal, plan
from experiments.random_draw import POINTS, SEEDS
from scripts.audit_bank77 import REPORTS, ROOT, canonical, require, sha

OUT = ROOT / "benchmark/random77/layout.json"


def schedule(seed):
    labels = json.loads((REPORTS / "source.json").read_bytes())["train_labels"]
    lengths = json.loads((REPORTS / "lengths.json").read_bytes())
    groups = [[] for _ in range(77)]
    for j, label in enumerate(labels):
        groups[label].append(j)
    for g in groups:
        g.sort(key=lambda i: sha(f"{seed}/{i}".encode()))
    prefix = [j for g in groups for j in g[len(g) // 5 :]]
    suffix = [j for g in groups for j in g[: len(g) // 5]]
    batches = []
    for offset, ids in enumerate([prefix, suffix]):
        for epoch in range(2):
            rng = random.Random((seed + offset) * 10 + epoch)
            order = ids.copy()
            rng.shuffle(order)
            by_length = {}
            for i in order:
                by_length.setdefault(lengths[i], []).append(i)
            seq = [i for size in sorted(by_length) for i in by_length[size]]
            chunks = [seq[i : i + 32] for i in range(0, len(seq), 32)]
            rng.shuffle(chunks)
            batches.extend(chunks)
    require(len(batches) == 628 and len(prefix) == 8033, "Shape mismatch")
    # Check against the older experiment's public schedule after filtering.
    prior = json.loads((REPORTS / f"repair-{seed}.json").read_bytes())["common"]
    omit = set(prior["excluded"])
    cropped = [[i for i in row if i not in omit] for row in batches]
    require(canonical(cropped) == prior["schedule"], "Training order changed")
    return labels, prefix, batches


def histogram(labels, batches, mode):
    """Counts of possible choices, without rounding tiny probabilities."""
    if mode not in ("single", "topics"):
        raise ValueError("Unknown deletion law")
    counts = Counter(labels)
    seen = set()
    mass = []

    def choices():
        return prod(counts.values()) if mode == "topics" else len(labels) - len(seen)

    total = choices()
    previous = total
    for row in batches:
        for i in row:
            if i not in seen:
                seen.add(i)
                counts[labels[i]] -= 1
        now = choices()
        mass.append(previous - now)
        previous = now
    require(len(seen) == len(labels) and sum(mass) == total, "Incomplete schedule")
    return mass


def benefit(hist, points):
    return sum(w * max([0] + [i for i in points if i <= t]) for t, w in enumerate(hist))


def summary(seed, mode):
    labels, _, batches = schedule(seed)
    hist = histogram(labels, batches, mode)
    total = sum(hist)
    value, points = optimal(hist, len(POINTS) - 1)
    one, best = optimal(hist, 1)
    require(value == benefit(hist, points) and one == benefit(hist, best), "Backtracking")
    # Illustrative deployment. Quotas are checkpoint counts, not measurements.
    safe = plan(hist, [10, 5, 4], 1)
    costs = {
        "old": benefit(hist, [504]),
        "best_single": one,
        "grid": benefit(hist, list(POINTS)),
        "optimized": value,
        "one_server_down": safe["saved"],
        "all": sum(i * w for i, w in enumerate(hist)),
    }
    return dict(
        seed=seed,
        mode=mode,
        choices=total,
        first=hist,
        best_single=best,
        optimized=points,
        resilient=safe["servers"],
        protected=safe["points"],
        saved=costs,
        expected_replay={k: round(len(hist) - x / total, 8) for k, x in costs.items()},
        late=sum(hist[504:]),
        no_grid_checkpoint=sum(hist[:32]),
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--check", action="store_true")
    args = cli.parse_args()
    results = [summary(s, m) for s in SEEDS for m in ("single", "topics")]
    for r in results:
        print(
            r["mode"],
            r["seed"],
            r["best_single"],
            r["expected_replay"],
            "P(no usable grid point)",
            r["no_grid_checkpoint"] / r["choices"],
        )
    if args.check:
        require(results == json.loads(OUT.read_bytes()), "Unexpected checkpoint report")
    else:
        with OUT.open("x") as f:
            json.dump(results, f, separators=(",", ":"))
            f.write("\n")
