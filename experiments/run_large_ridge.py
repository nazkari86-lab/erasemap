"""Matched cached-feature baselines for an exact sufficient-statistics update."""

import argparse
import hashlib
import json
import os
import random
import time
from pathlib import Path
from statistics import median

import numpy as np

from experiments.large_features import SCALE, bank_rows, pairs
from scripts.large_inputs import ROOT, verify

REG = SCALE**2


def stats(x, y):
    # Integers and every partial sum are exactly representable as binary64.
    if len(x) != len(y) or len(x) * REG >= 2**53:
        raise ValueError("Invalid count")
    return x.T @ x, x.T @ y


def update(state, x, y, sign):
    delta = stats(x, y)
    return tuple(a + sign * b for a, b in zip(state, delta, strict=True))


def solve(state):
    a, b = state
    z = a.copy()
    z.flat[:: 1 + len(z)] += REG
    return np.linalg.solve(z, b)


def woodbury(inv, w, x, y):
    # Comparison only: a persistent inverse must also be refreshed.
    f = inv @ x.T
    k = -(x @ f)
    k.flat[:: len(k) + 1] += 1
    change = np.linalg.solve(k, f.T).T
    return inv + change @ f.T, w - change @ (y - x @ w)


def compare(a, b):
    if not all(np.array_equal(x, y) for x, y in zip(a, b, strict=True)):
        raise ValueError("Unequal statistics")
    wa, wb = solve(a), solve(b)
    if not np.array_equal(wa, wb) or not np.isfinite(wa).all():
        raise ValueError("Different ridge solution")
    return wa


def digest(x):
    return hashlib.sha256(np.ascontiguousarray(x).tobytes()).hexdigest()


def baseline(x, y):
    t = time.perf_counter()
    state = stats(x, y)
    w = solve(state)
    base = time.perf_counter() - t
    t = time.perf_counter()
    z = state[0].copy()
    z.flat[:: 1 + len(z)] += REG
    inv = np.linalg.inv(z)
    return state, w, inv, dict(first_fit_s=base, inversion_s=time.perf_counter() - t)


def matched(x, y, original, removed, retained):
    state, w, inv, _ = original
    d = x[removed]
    z = y[removed]

    def refit():
        return solve(stats(x[retained], y[retained]))

    def partial():
        return solve(update(state, x[removed], y[removed], -1))

    def rank():
        return woodbury(inv, w, x[removed], y[removed])[1]

    repaired = update(state, d, z, -1)
    reference = stats(x[retained], y[retained])
    fit = compare(repaired, reference)
    if np.array_equal(fit, w):
        raise ValueError("No signal in full model")
    approximate = rank()
    rel = float(np.linalg.norm(fit - approximate) / np.linalg.norm(fit))
    timings = {k: [] for k in ("partial", "full", "rank")}
    methods = list(zip(timings, (partial, refit, rank), strict=True))
    for i in range(6):
        order = methods[i % 3 :] + methods[: i % 3]
        for name, fn in order if i < 3 else reversed(order):
            t = time.perf_counter()
            value = fn()
            timings[name].append(round(1000 * (time.perf_counter() - t), 5))
            if name != "rank" and not np.array_equal(value, fit):
                raise ValueError("Unexpected timing result")
    row = dict(
        removed=len(d),
        retain=len(retained),
        exact_stats=True,
        exact_weights=True,
        grams=[digest(a) for a in repaired],
        solution=digest(fit),
        rank_relative_error=rel,
        timing_ms=timings,
        median_ms={k: median(v) for k, v in timings.items()},
    )
    return row, fit, repaired


def banking(features):
    rows = bank_rows("train")
    test = bank_rows("test")
    train = []
    future = []
    for c in range(77):
        ids = sorted(
            (i for i, r in enumerate(rows) if r[1] == c),
            key=lambda i: hashlib.sha256(rows[i][0].encode()).digest(),
        )
        train += ids[:-4]
        future += ids[-4:]
    x = features[train]
    labels = np.array([label for _, label in rows + test])
    y = np.eye(77)[labels] * SCALE
    original = baseline(x, y[train])
    xt = features[len(rows) :]
    base = (xt @ original[1]).argmax(1)
    truth = labels[len(rows) :]
    out = []
    for seed in (13, 37, 71):
        ids = list(range(len(train)))
        random.Random(seed).shuffle(ids)
        for count in (1, 10, 100, 1000):
            gone = ids[:count]
            kept = sorted(ids[count:])
            row, fit, state = matched(x, y[train], original, gone, kept)
            # Independent refit appends the reserved examples to the retained rows.
            all_kept = [train[i] for i in kept] + future
            cont = compare(
                update(state, features[future], y[future], 1),
                stats(features[all_kept], y[all_kept]),
            )
            now = xt @ fit
            nxt = xt @ cont
            row.update(
                seed=seed,
                correct=int((now.argmax(1) == truth).sum()),
                next_correct=int((nxt.argmax(1) == truth).sum()),
                changed_labels=int((now.argmax(1) != base).sum()),
                next_weights=digest(cont),
                exact_future=True,
                next_logits=digest(nxt),
                logits=digest(now),
            )
            out.append(row)
            print("bank", seed, count, row["median_ms"], row["correct"], flush=True)
    return dict(
        train=len(train),
        test=len(test),
        future=len(future),
        base_correct=int((base == truth).sum()),
        setup=original[3],
        trials=out,
    )


def retrieval(x, y):
    full = pairs("full")
    mapping = {r: i for i, r in enumerate(full)}
    if len(mapping) != 4000:
        raise ValueError("Nonunique text pair")
    original = baseline(x[:4000], y[:4000])
    offset = 4000
    out = []
    for split, rest in [("01", "99"), ("05", "95"), ("10", "90")]:
        gone = [mapping[r] for r in pairs("forget" + split)]
        kept = [mapping[r] for r in pairs("retain" + rest)]
        if sorted(gone + kept) != list(range(4000)):
            raise ValueError("Overlapping or incomplete external partition")
        hold = list(range(offset, offset + len(pairs("holdout" + split))))
        offset += len(hold)
        row, fit, _ = matched(x[:4000], y[:4000], original, gone, kept)
        row.update(split=split)
        gallery = np.vstack([y[:4000], y[hold]])
        gallery /= np.linalg.norm(gallery, axis=1, keepdims=True)
        for tag, indices in (("removed", gone), ("retained", kept), ("unseen", hold)):
            target = gallery[np.arange(4000, len(gallery)) if tag == "unseen" else indices]

            def hits(param):
                query = x[indices] @ param
                ids = (query @ gallery.T).argmax(1)
                return int((gallery[ids] == target).all(axis=1).sum())

            row[tag + "_hits"] = dict(n=len(indices), before=hits(original[1]), after=hits(fit))
        print(
            "tofu", split, row["removed_hits"], row["retained_hits"], row["median_ms"], flush=True
        )
        out.append(row)
    return dict(total=len(full), setup=original[3], trials=out)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("features", type=Path)
    ap.add_argument("--output", type=Path, required=True)
    args = ap.parse_args()
    with np.load(args.features, allow_pickle=False) as f:
        info = json.loads(str(f["info"]))
        if (
            info["pins"] != verify({"bank", "bge", "tofu"})
            or info["scale"] != SCALE
            or info["code"]
            != hashlib.sha256(
                Path(__file__).with_name("large_features.py").read_bytes()
            ).hexdigest()
        ):
            raise ValueError("Unexpected input")
        arrays = {}
        for k, n in (("bank", 13083), ("question", 4640), ("answer", 4640)):
            v = f[k]
            if (
                digest(v) != info[k]["sha256"]
                or v.shape != (n, 768)
                or v.dtype != np.int16
                or np.abs(v.astype(np.int32)).max() > SCALE
            ):
                raise ValueError("Invalid features")
            arrays[k] = v.astype(np.float64)
    result = dict(
        info=info,
        numpy=np.__version__,
        threads=os.environ.get("VECLIB_MAXIMUM_THREADS"),
        code=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        protocol=hashlib.sha256((ROOT / "benchmark/large10.txt").read_bytes()).hexdigest(),
        bank=banking(arrays["bank"]),
        tofu=retrieval(arrays["question"], arrays["answer"]),
    )
    with args.output.open("x") as f:
        json.dump(result, f, indent=2, allow_nan=False)
        f.write("\n")
