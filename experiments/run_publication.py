"""Re-evaluate the integrated scheduler on every distinct query using direct rank checks."""

import argparse
import json
import random
from collections import Counter
from pathlib import Path

import numpy as np

from erasemap.basket import bank, init, load
from erasemap.catalog import quant
from erasemap.publication import schedule
from erasemap.transition import tables


def evaluate(a, b, leaders, groups):
    # Independent rank test. Ignore outsiders bounded below fifth place throughout.
    if len(a) == 0:
        return 0
    mask = np.zeros(a.shape, dtype=bool)
    np.put_along_axis(mask, leaders, True, axis=1)
    floor = np.min(np.take_along_axis(np.minimum(a, b), leaders, axis=1), axis=1)
    danger = (np.maximum(a, b) > floor[:, None]) & ~mask
    outsider = np.flatnonzero(danger.any(axis=0))
    if not len(outsider):
        return 0
    relevant = set(outsider) | set(leaders.flatten())
    state = a.copy()
    bad = np.zeros(len(a), bool)
    for group in groups:
        active = list(relevant.intersection(group))
        if not active:
            continue
        state[:, active] = b[:, active]
        worst = np.min(np.take_along_axis(state, leaders, axis=1), axis=1)
        best = np.max(np.where(danger[:, outsider], state[:, outsider], -np.inf), axis=1)
        bad |= worst < best
    assert (state[:, list(relevant)] == b[:, list(relevant)]).all()
    return int(bad.sum())


def study(source, raw):
    totals = Counter()
    rows = []
    for owner in load(source).examples():
        old, clean, ids, model = tables(source, owner)
        if raw:
            q = np.array([model.get(i, init(i)).w for i in ids])

            def project(weights):
                vectors = np.array([weights.get(i, init(i)).w for i in range(4096, 8192)])
                return sum(q[:, j, None] * vectors[None, :, j] for j in range(8))

            a, b = project(bank(source).current), project(model)
            changed = list(map(int, np.flatnonzero((a != b).any(axis=0))))
        else:
            q = np.array([quant(model.get(i, init(i))) for i in ids], dtype=np.int64)
            a, b = q @ np.array(old).T, q @ np.array(clean).T
            changed = [i for i in range(4096) if old[i] != clean[i]]
        # Produce independent ordinal keys across both versions including ties.
        v = np.concatenate((a, b), axis=1)
        labels = np.tile(np.arange(4096), 2)
        order = np.lexsort((-np.broadcast_to(labels, v.shape), v), axis=1)
        vals = np.take_along_axis(v, order, axis=1)
        diff = (np.diff(vals, axis=1) != 0) | (np.diff(labels[order], axis=1) != 0)
        ranks = np.cumsum(np.column_stack((np.ones(len(v), dtype=int), diff)), axis=1)
        rank = np.take_along_axis(ranks, np.argsort(order, axis=1), axis=1)
        x, y = rank[:, :4096], rank[:, 4096:]
        left = np.argsort(-x, axis=1)[:, :5]
        right = np.argsort(-y, axis=1)[:, :5]
        eligible = (np.sort(left, axis=1) == np.sort(right, axis=1)).all(axis=1)
        info = Counter(queries=len(ids), included=int(eligible.sum()))
        plans = {}
        for name, size in [("first32", 32), ("all", len(ids))]:
            result = schedule(a[:size].tolist(), b[:size].tolist())
            assert result["included"] == np.flatnonzero(eligible[:size]).tolist()
            groups = result["groups"]
            rest = set(changed) - {i for group in groups for i in group}
            groups.extend([[i] for i in sorted(rest)])
            assert sorted(i for g in groups for i in g) == changed
            plans[name] = groups
        shared = [g for g in plans["all"] if len(g) > 1]
        info.update(vulnerable=len(result["vulnerable"]), joint_groups=len(shared))
        shuffled = changed.copy()
        random.Random(41).shuffle(shuffled)
        for name, seq in [("id", changed), ("reverse", changed[::-1]), ("shuffle", shuffled)]:
            plans[name] = [[i] for i in seq]
        plans["switch"] = [changed]
        for label, mask in [
            ("known", np.arange(len(ids)) < 32),
            ("additional", np.arange(len(ids)) >= 32),
        ]:
            ii = np.flatnonzero(mask & eligible)
            info[label] = len(ii)
            for method, g in plans.items():
                value = evaluate(x[ii], y[ii], left[ii], g)
                info[label + "_" + method] = value
                if method in ["switch", "all"] or (label == "known" and method == "first32"):
                    assert value == 0
        totals.update(info)
        rows.append(dict(owner=owner, cycles=shared, counts=info))
    print(source, "float" if raw else "quantized", dict(totals), flush=True)
    return dict(totals=totals, histories=rows)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--check", action="store_true")
    args = p.parse_args()
    out = Path("benchmark/results/publication.json")
    data = {
        kind: {source: study(source, kind == "float") for source in ["click", "retail"]}
        for kind in ["quantized", "float"]
    }
    if args.check:
        if json.loads(out.read_text()) != data:
            raise SystemExit("Scheduler results changed")
    else:
        out.write_text(json.dumps(data, indent=2) + "\n")
