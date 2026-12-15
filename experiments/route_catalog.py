"""End-to-end fixed membership service on both original public-history datasets."""

import argparse
import json
from collections import Counter
from pathlib import Path

import numpy as np

from erasemap.basket import init, load
from erasemap.catalog import quant
from erasemap.divert import plan
from erasemap.publication import schedule
from erasemap.transition import tables
from experiments.run_publication import evaluate


def study(source):
    rows = []
    totals = Counter()
    for owner in load(source).examples():
        old, clean, ids, model = tables(source, owner)
        q = np.array([quant(model.get(i, init(i))) for i in ids], dtype=np.int64)
        a, b = q @ np.array(old).T, q @ np.array(clean).T
        order = np.arange(a.shape[1])
        x, y = a * (a.shape[1] + 1) - order, b * (a.shape[1] + 1) - order
        left = np.argsort(-x, axis=1)[:, :5]
        right = np.argsort(-y, axis=1)[:, :5]
        mandatory = np.where((np.sort(left) != np.sort(right)).any(axis=1))[0].tolist()
        p = plan(a.tolist(), b.tolist(), capacity=1)
        if p["status"] != "OPTIMAL" or p["mandatory"] != mandatory:
            raise ValueError("No valid endpoint plan")
        dirty = [i for i, (v, u) in enumerate(zip(old, clean, strict=True)) if v != u]
        g = p["groups"]
        touched = [i for v in g for i in v]
        g.extend([[j] for j in sorted(set(dirty) - set(touched))])
        if sorted(v[0] for v in g) != dirty or any(len(v) != 1 for v in g):
            raise ValueError("Bad publication order")
        ii = np.array(p["direct"], dtype=int)
        if sorted(p["divert"] + p["direct"]) != list(range(len(ids))) or evaluate(
            x[ii], y[ii], left[ii], g
        ):
            raise ValueError("Unstable visible set")
        base = schedule(a.tolist(), b.tolist())
        # Alternative: publish by increasing or decreasing item ID, divert every
        # endpoint-stable query for which that order changes the observed set.
        included = np.array(base["included"], dtype=int)

        def count(sequence, mandatory=mandatory, x=x, y=y, left=left, included=included):
            return len(mandatory) + evaluate(
                x[included], y[included], left[included], [[j] for j in sequence]
            )

        forward, reverse = count(dirty), count(dirty[::-1])
        if p["cost"] > min(forward, reverse):
            raise ValueError("Dominated by fixed order")
        row = dict(
            queries=len(ids),
            forced=len(mandatory),
            forward=forward,
            reverse=reverse,
            cautious=len(mandatory) + len(base["vulnerable"]),
            optimized=p["cost"],
            direct=len(ii),
            mismatches=0,
        )
        totals.update(row)
        rows.append(
            dict(
                owner=owner,
                optional=[ids[j] for j in p["divert"] if j not in mandatory],
                counts=row,
            )
        )
        print(source, owner, row, flush=True)
    return dict(totals=totals, rows=rows)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    output = Path("benchmark/results/route-catalog.json")
    result = {k: study(k) for k in ("click", "retail")}
    if args.check:
        if json.loads(output.read_bytes()) != result:
            raise ValueError("Changed routing result")
    else:
        with output.open("x") as f:
            json.dump(result, f, indent=2)
            f.write("\n")
    print([x["totals"] for x in result.values()])
