"""No unseen query is used to choose what to overlay or in which order to write."""

import argparse
import json
from collections import Counter
from pathlib import Path

import numpy as np

from erasemap.basket import init, load
from erasemap.catalog import quant
from erasemap.overlay import Overlay
from erasemap.publication import schedule
from erasemap.transition import tables

OUTPUT = Path("benchmark/results/unseen.json")
K = 5


def trial(source, owner):
    old, clean, ids, model = tables(source, owner)
    view = Overlay.freeze(old, clean)

    def vectors(items):
        return np.array([quant(model.get(i, init(i))) for i in items], dtype=np.int64)

    u = np.asarray(old)
    v = np.asarray(clean)
    q0 = vectors(ids[:32])
    plan = schedule((q0 @ u.T).tolist(), (q0 @ v.T).tolist(), K)
    groups = plan["groups"]
    changed = [j for j, _ in view.patches]
    done = {j for g in groups for j in g}
    groups.extend([[j] for j in sorted(set(changed) - done)])
    if sorted(j for g in groups for j in g) != changed:
        raise ValueError("Missing or repeated writes")
    # Only now construct the held-out queries.
    q = vectors(ids[32:])
    m, n = len(q), len(old)
    clean_values = q @ v.T
    oracle = np.argsort(-clean_values, axis=1, kind="stable")[:, :K]
    # Combined integer keys give smaller ID priority; range <= 8 * 1023^2 * 4096.
    labels = np.arange(n)
    a = (q @ u.T) * n - labels
    b = clean_values * n - labels
    start = np.argsort(-a, axis=1)[:, :K]
    same = (np.sort(start, axis=1) == np.sort(oracle, axis=1)).all(1)
    fixed = [i for i, _ in view.fixed]

    def top(matrix):
        return np.argsort(-matrix, axis=1)[:, :K]

    best_fixed = np.array(fixed, dtype=int)[top(a[:, fixed])]
    cols = np.concatenate((best_fixed, np.broadcast_to(changed, (m, len(changed)))), axis=1)

    # Everything outside these columns is outranked by k never-changing rows.
    def select(state):
        return np.take_along_axis(cols, top(np.take_along_axis(state, cols, axis=1)), axis=1)

    if not np.array_equal(select(b), oracle):
        raise ValueError("Clean merge failed")
    threshold = np.take_along_axis(b, oracle[:, -1:], axis=1)
    above = (a >= threshold).sum(axis=1)
    ceiling = min(n, K + len(changed))
    raw_set = np.zeros(m, bool)
    raw_order = np.zeros(m, bool)
    depth = Counter()
    calls = Counter()
    states = 0
    raw = 0
    state = a.copy()
    seen = u.copy()
    for index, g in enumerate([[], *groups]):
        if g:
            above += (b[:, g] >= threshold).sum(axis=1) - (state[:, g] >= threshold).sum(axis=1)
            state[:, g] = b[:, g]
            seen[g] = v[g]
        # Apply the patch to the active candidate set in every physical state.
        candidates = np.take_along_axis(state, cols, axis=1)
        candidates[:, K:] = b[:, changed]
        served = np.take_along_axis(cols, top(candidates), axis=1)
        plain = select(state)
        raw_set |= (np.sort(plain, axis=1) != np.sort(oracle, axis=1)).any(1)
        diff = (plain != oracle).any(1)
        raw_order |= diff
        raw += int(diff.sum())
        # End of prefix falls at or BELOW threshold iff it is strictly past all
        # greater keys. Equality suffices and no hit past k+|D| is needed.
        equal = state[np.arange(m), oracle[:, -1]] == threshold[:, 0]
        required = np.minimum(ceiling, np.maximum(K, above - equal + 1))
        for x in required.tolist():
            width = K
            while width < x:
                width = min(width * 2, ceiling)
            depth[width] += 1
        if not np.array_equal(served, oracle):
            raise ValueError("Reader returned the wrong order")
        states += m
        if index == len(groups) // 2:
            reader = view.bind(seen.tolist())
            for z, vec in enumerate(q.tolist()):
                order, num = reader.query(vec, K)
                if order != [(-int(clean_values[z, j]), int(j)) for j in oracle[z]]:
                    raise ValueError("Adaptive query mismatch")
                predicted = K
                while predicted < required[z]:
                    predicted = min(2 * predicted, ceiling)
                if num != predicted:
                    raise ValueError("Wrong prefix length")
                calls[num] += 1
    if not np.array_equal(state, b):
        raise ValueError("Failed to finish")
    return dict(
        owner=owner,
        heldout=m,
        changed=len(changed),
        eligible=int(same.sum()),
        raw_eligible_errors=int((raw_set & same).sum()),
        raw_order_errors=int(raw_order.sum()),
        raw_state_errors=raw,
        read_pairs=states,
        max_prefix=ceiling,
        estimated_depth=dict(sorted(depth.items())),
        measured_depth=dict(sorted(calls.items())),
        adaptive_queries=sum(calls.values()),
        overlay_errors=0,
    )


def run():
    rows = {
        key: [trial(key, owner) for owner in load(key).examples()] for key in ("click", "retail")
    }
    all_rows = rows["click"] + rows["retail"]
    totals = {
        k: sum(d[k] for d in all_rows)
        for k in (
            "heldout",
            "eligible",
            "raw_eligible_errors",
            "raw_order_errors",
            "raw_state_errors",
            "read_pairs",
            "adaptive_queries",
            "overlay_errors",
        )
    }
    totals["first_page"] = sum(d["measured_depth"].get(K, 0) for d in all_rows)
    if [totals[k] for k in ("heldout", "eligible", "raw_eligible_errors")] != [7048, 6464, 17]:
        raise ValueError("Baseline did not reproduce")
    return dict(results=rows, totals=totals)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    value = run()
    encoded = json.dumps(value, indent=2, allow_nan=False) + "\n"
    if args.check:
        if json.loads(encoded) != json.loads(OUTPUT.read_text()):
            raise SystemExit("New run differs")
    else:
        with OUTPUT.open("x") as f:
            f.write(encoded)
    print(value["totals"])
