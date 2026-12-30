"""All leave-one-out trials for a globally centered, quantized prototype classifier."""

import argparse
import json
from pathlib import Path

import numpy as np
import torch

from experiments.scale_replay import load, sha

SCALE = 131072


def unit(a):
    norms = np.linalg.norm(a, axis=1, keepdims=True)
    if not np.all(np.isfinite(norms) & (norms > 0)):
        raise ValueError("norms")
    return a / norms


def predict(sums, counts, q, frozen=None):
    # No division in the persistent state. Update the global mean for every class.
    total = sums.sum(0) if frozen is None else frozen[0]
    n = int(counts.sum()) if frozen is None else frozen[1]
    centers = n * sums - counts[:, None] * total
    scores = unit(q * n - total) @ unit(centers).T
    if not np.isfinite(scores).all():
        raise ValueError("scores")
    return scores


def encode(state, counts, scores):
    return dict(
        state=sha(state.tobytes() + counts.tobytes()),
        scores=sha(scores.tobytes()),
        pred=scores.argmax(1).tolist(),
    )


def compare(folder):
    torch.set_num_threads(1)
    m, x, y, n = load(folder)
    y = y.numpy()
    k = int(y.max() + 1)
    h, z = (unit(x[name][: len(y)].double().numpy()) for name in ("h", "z"))
    codes = np.rint(np.concatenate((h, z), axis=1) * SCALE).astype(np.int64)
    q = codes[n:]
    ids = np.arange(n)
    classes = y[:n]
    counts = np.bincount(classes)
    if counts.min() < 2 or int(np.abs(codes).max()) > SCALE or 2 * n * n * SCALE >= 2**63:
        raise ValueError("invalid support or integer range")
    initial = np.zeros((k, codes.shape[1]), dtype=np.int64)
    for v, g in zip(codes[:n], classes, strict=True):
        initial[g] += v
    baseline = predict(initial, counts, q)
    before = encode(initial, counts, baseline)
    trials = []
    for i, g in enumerate(classes):
        repaired = initial.copy()
        repaired[g] -= codes[i]
        cnt = counts.copy()
        cnt[g] -= 1
        # Rebuild every class from all surviving rows, no original totals.
        keep = ids[ids != i]
        ordered = keep[np.argsort(classes[keep], kind="stable")]
        labels, starts, totals = np.unique(classes[ordered], return_index=True, return_counts=True)
        reference = np.add.reduceat(codes[ordered], starts, axis=0)
        if (
            not np.array_equal(labels, np.arange(k))
            or not np.array_equal(reference, repaired)
            or not np.array_equal(cnt, totals)
        ):
            raise ValueError(f"state {i}")
        fix = predict(repaired, cnt, q)
        clean = predict(reference, totals, q)
        if not np.array_equal(fix, clean):
            raise ValueError(f"scores {i}")
        stale = predict(repaired, cnt, q, (initial.sum(0), n))
        trials.append(
            dict(
                omit=i,
                repair=encode(repaired, cnt, fix),
                clean=encode(reference, totals, clean),
                stale=stale.argmax(1).tolist(),
            )
        )
    return dict(
        model=m["model"],
        features=m["features"],
        code=sha(Path(__file__).read_bytes()),
        scale=SCALE,
        codes=sha(codes.tobytes()),
        before=before,
        trials=trials,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("dest", type=Path)
    args = parser.parse_args()
    report = compare(args.folder)
    args.dest.write_text(json.dumps(report, separators=(",", ":")) + "\n")
    print(report["model"], len(report["trials"]))
