"""Measure every legal deletion and individual file failure on exact moments."""

import argparse
import json
from collections import Counter
from itertools import combinations
from pathlib import Path

from erasemap.pair_archive import DELETIONS, edges, placement, plan, rank, restore
from erasemap.pair_data import LOCK, public
from scripts.verify_pair_rank import isolated, minimum

TRIANGLES = ((0, 1), (1, 2), (0, 2), (3, 4), (4, 5), (3, 5), (6, 7), (6, 7))
DUP = tuple((i, i + 1) for i in range(0, 8, 2) for _ in range(2))


def matching(arcs, counts, keep):
    # Exhaustive subset matching on the remaining graph.
    best = 0
    for size in range(1, 1 + len(keep) // 2):
        for choice in combinations(arcs, size):
            used = set().union(*choice)
            if len(used) == size * 2:
                best = max(best, sum(counts[i] for i in used))
    return sum(counts[i] for i in keep) - best


def run(name):
    ds = public(name)
    c = ds.counts
    blocks = [ds.block(rows) for rows in ds.train]
    order = placement(c)
    programs = {
        "ring": edges(order),
        "fixed": edges(tuple(range(8))),
        "duplicates": DUP,
        "triangles": TRIANGLES,
        "matching": edges(order),
    }
    leaks = {k: isolated(arcs) for k, arcs in programs.items()}
    if any(leaks[k] for k in programs if k != "triangles") or leaks["triangles"] != list(range(6)):
        raise ValueError("Wrong singleton visibility")
    summaries = tuple(blocks[i].combine(blocks[j]) for i, j in edges(order))
    checks = 0
    details = []
    for drop in DELETIONS:
        keep = tuple(i for i in range(8) if i not in drop)
        correct = ds.block(tuple(row for i in keep for row in ds.train[i]))
        costs = {
            "replay": [correct.count] * 9,
            "single": [0] + [c[i] if i in keep else 0 for i in range(8)],
        }
        opens = []
        for k, arcs in programs.items():
            series = []
            for loss in range(-1, 8):
                available = tuple(
                    sorted(
                        edge
                        for j, edge in enumerate(arcs)
                        if j != loss and not set(edge).intersection(drop)
                    )
                )
                if k == "matching":
                    score = matching(available, c, keep)
                    if score != plan(order, drop, loss, c, positive=True).cost:
                        raise ValueError("Positive-only mismatch")
                else:
                    score = minimum(keep, available, c)
                if k == "ring":
                    p = plan(order, drop, loss, c)
                    # The benchmark uses precomputed block values in place of raw reads.
                    # Actual input callbacks are exercised in the dashboard pathway.
                    if (
                        p.cost != score
                        or restore(p, c, summaries.__getitem__, blocks.__getitem__) != correct
                    ):
                        raise ValueError("Rational optimum or reconstructed statistics mismatch")
                    opens.append(len(p.files))
                    checks += 1
                series.append(score)
            costs[k] = series
        details.append(dict(excluded=[ds.ids[i] for i in drop], cost=costs, ring_files=opens))
    summary = {}
    for k in details[0]["cost"]:
        costs = [r["cost"][k] for r in details]
        summary[k] = dict(
            intact=sum(x[0] for x in costs),
            worst=sum(max(x[1:]) for x in costs),
            separate=sum(sum(x[1:]) for x in costs),
        )
    w, n, _ = rank(order, c)
    if (w, n) != (summary["ring"]["worst"], summary["ring"]["intact"]):
        raise ValueError("Cost aggregation mismatch")
    return dict(
        protocol=LOCK,
        dataset=name,
        order=order,
        singleton_counts=dict(single=8, replay=0, **{k: len(v) for k, v in leaks.items()}),
        totals=summary,
        checks=checks,
        rows=details,
        file_counts=dict(Counter(str(n) for r in details for n in r["ring_files"])),
        success=all(w < summary[k]["worst"] for k in ("duplicates", "matching")),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    options = parser.add_mutually_exclusive_group(required=True)
    options.add_argument("--output", type=Path)
    options.add_argument("--check", type=Path)
    args = parser.parse_args()
    result = {}
    for name in ("mhealth", "har"):
        r = run(name)
        result[name] = r
        print(name, r["checks"], r["success"], r["totals"], flush=True)
    raw = json.dumps(result, sort_keys=True, separators=(",", ":")) + "\n"
    if args.check:
        if raw.encode() != args.check.read_bytes():
            raise ValueError("Pair recovery mismatch")
    else:
        with args.output.open("x") as f:
            f.write(raw)
