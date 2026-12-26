"""Independent audit using full rankings and the mandatory-set formula; no EraSeMap imports."""

import argparse
import hashlib
import json
from math import isqrt
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]


def audit(features, report):
    with np.load(features, allow_pickle=False) as obj:
        data = obj["bank"]
    if (
        data.shape != (13083, 768)
        or data.dtype != np.int16
        or hashlib.sha256(data.tobytes()).hexdigest() != report["features"]
    ):
        raise ValueError("Feature mismatch")
    labels = np.asarray(
        json.loads((ROOT / "benchmark/bank77/source.json").read_bytes())["train_labels"]
    )
    train = data[:10003].astype(np.int64)
    q = data[10003:].astype(np.int64)

    def build(y):
        x = np.stack([train[y == i].sum(axis=0) for i in range(77)])
        return np.round(1048576 * x / np.sqrt(np.sum(x * x, axis=1))[:, None]).astype(np.int64)

    old = build(labels)
    old_scores = q @ old.T
    trials = report["trials"] + report["legacy"]
    if len(trials) != (6 if report["platform"] == "mac" else 3):
        raise ValueError("Missing trials")
    for t, trial in enumerate(trials):
        y = labels.copy()
        y[trial["removed"]] = -1
        goal = build(y)
        final = q @ goal.T
        ranking = np.argsort(-final, kind="stable")[:, :5].tolist()
        digest = hashlib.sha256(json.dumps(ranking, separators=(",", ":")).encode()).hexdigest()
        if trial["oracle"] != digest:
            raise ValueError("Reference ranking")
        meta = []
        for u, v in zip(old.tolist(), goal.tolist(), strict=True):
            a = sum(x * x for x in u)
            b = sum(x * x for x in v)
            g = sum(x * z for x, z in zip(u, v, strict=True))
            meta.append((a, b, g))
        count = 0
        for i, n, raw, tie, base, proj in trial["records"]:
            pending = trial["writes"][n:]
            state = final[i].copy()
            state[pending] = old_scores[i, pending]
            order = ranking[i]
            if int(np.argsort(-state, kind="stable")[:5].tolist() != order) != raw:
                raise ValueError("Physical ranking")
            last = order[-1]
            kth = int(final[i, last])
            if int((final[i] == kth).sum() > 1) != tie:
                raise ValueError("Cutoff tie")
            q2 = int(q[i] @ q[i])
            p = r = 0
            for j in pending:
                a, b, g = meta[j]
                h = int(old_scores[i, j])
                # Test the rational bound by squaring; no call to the online reader.
                # Larger ID needs at least one extra point to beat the threshold.
                threshold = kth + int(j > last)
                d = q2 * (a + b - 2 * g)
                r += int(d >= 1 and (threshold <= h or (threshold - h) ** 2 <= d))
                if a:
                    delta = (q2 * a - h * h) * (b * a - g * g)
                    center = h * g
                    diff = a * threshold - center
                    qualifies = diff <= 0 or diff**2 <= delta
                    actual = int(final[i, j])
                    ambiguous = (
                        min((a * (actual + 1) - center) ** 2, (a * (actual - 1) - center) ** 2)
                        <= delta
                    )
                    p += int(qualifies and ambiguous)
                else:
                    p += int(isqrt(d) > 0 and threshold <= isqrt(d))
            if (base, proj) != (r, p):
                raise ValueError((t, i, base, proj, r, p))
            count += 1
        print(t, count, "query records and mandatory counts verified")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("features", type=Path)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    audit(args.features, json.loads(args.report.read_bytes()))
