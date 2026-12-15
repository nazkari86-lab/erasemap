"""Measure query-neighbourhood coverage. Saved study includes every selected owner."""

import argparse
import json
from math import isqrt
from pathlib import Path

import numpy as np

from erasemap.basket import init, load
from erasemap.catalog import quant
from erasemap.robust import balls, protected
from erasemap.transition import tables


def run(source):
    results = []
    for owner in load(source).examples():
        old, clean, ids, m = tables(source, owner)
        qs = [quant(m.get(i, init(i))) for i in ids]
        changed = [j for j in range(len(old)) if old[j] != clean[j]]
        a = np.asarray(qs) @ np.asarray(old).T
        b = np.asarray(qs) @ np.asarray(clean).T
        first = np.argsort(-a, kind="stable", axis=1)[:, :5]
        last = np.argsort(-b, kind="stable", axis=1)[:, :5]
        for r in (1, 4, 16):
            for scope, count in (("first32", 32), ("all", len(ids))):
                # Limit Python dot products to vectors which might reach the boundary.
                u = np.asarray(old)
                v = np.asarray(clean)
                bound = 2 * r * (1 + isqrt(int(max((u * u).sum(1).max(), (v * v).sum(1).max()))))
                floor = np.take_along_axis(np.minimum(a, b), first, axis=1).min(1)
                maybe = np.any(np.maximum(a, b)[:count] + bound >= floor[:count, None], axis=0)
                chosen = np.flatnonzero(maybe).tolist()
                left = [old[i] for i in chosen]
                right = [clean[i] for i in chosen]
                plan = balls(left, right, qs[:count], 5, r)
                admitted = [h["query"] for h in plan["anchors"]]
                baseline = (
                    balls(left, right, [qs[i] for i in admitted], 5, 0)
                    if admitted
                    else {"edges": []}
                )
                groups = [[chosen[j] for j in g] for g in plan["groups"]]
                groups += [[j] for j in sorted(set(changed) - set(chosen))]
                checks = []
                for i, q in enumerate(qs):
                    cert = protected(plan, q)
                    if cert is None:
                        continue
                    expected = {chosen[j] for j in cert}
                    if not expected == set(first[i]) == set(last[i]):
                        raise ValueError("Endpoint disagreement")
                    checks.append(i)
                if checks:
                    # Re-sort actual scores with the same tie rule at every relevant boundary.
                    state = a[checks].copy()
                    for g in groups:
                        state[:, g] = b[checks][:, g] if len(g) > 1 else b[np.ix_(checks, g)]
                        if not maybe[g].any():
                            continue
                        idx = np.argsort(-state[:, chosen], kind="stable", axis=1)[:, :5]
                        if not np.array_equal(
                            np.sort(np.asarray(chosen)[idx], axis=1), np.sort(first[checks], axis=1)
                        ):
                            raise ValueError("Membership change")
                    if not np.array_equal(state, b[checks]):
                        raise ValueError("Missing writes")
                results.append(
                    dict(
                        owner=owner,
                        radius=r,
                        scope=scope,
                        considered=count,
                        anchors=len(admitted),
                        extra=len([i for i in checks if i >= count]),
                        heldout=len(ids) - count,
                        baseline=len(baseline["edges"]),
                        edges=len(plan["edges"]),
                        joint=sum(len(g) > 1 for g in groups),
                    )
                )
    return results


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--check", action="store_true")
    args = p.parse_args()
    d = {source: run(source) for source in ["click", "retail"]}
    dest = Path("benchmark/results/coverage.json")
    if args.check:
        if json.loads(dest.read_text()) != d:
            raise SystemExit("Changed coverage")
    else:
        with dest.open("x") as f:
            json.dump(d, f, indent=2)
            f.write("\n")
    for name, x in d.items():
        for scope in ["first32", "all"]:
            for r in [1, 4, 16]:
                print(
                    name,
                    scope,
                    r,
                    {
                        k: sum(row[k] for row in x if row["scope"] == scope and row["radius"] == r)
                        for k in (
                            "considered",
                            "anchors",
                            "extra",
                            "heldout",
                            "baseline",
                            "edges",
                            "joint",
                        )
                    },
                )
