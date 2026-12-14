"""Recompute all fixed-design ranks. Paired descriptive counts, not IID inference."""

import argparse
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path

from erasemap.rank_audit import rank
from erasemap.rank_replay import ARMS, BANK, DIGEST, LOCK, SETS, bank, rows_for, validate
from scripts.verify_rank_oracle import rank as slow_rank

ROOT = Path(__file__).resolve().parents[1] / "benchmark"


def evaluate(t, check):
    validate(t)
    metrics = {k: Counter() for k in ARMS}
    signals = {}
    transcript = sha256()
    for method in ARMS:
        rows = rows_for(t, method)
        flags = []
        for i, y in enumerate(rows[20:]):
            group = SETS[i // 20]
            s = rank(rows[:20], y, 1)
            if check and i in (0, 20, 40) and (s.original, s.worst) != slow_rank(rows[:20], y):
                raise ValueError("rank arithmetic")
            if not s.original <= s.worst <= s.bound:
                raise ValueError("invalid rank bound")
            transcript.update(bytes([s.original, s.worst, s.bound, s.minimum]))
            flags.append(s.unusual)
            for what, flag in (
                ("signal", s.unusual),
                ("raw", s.original == 1),
                ("bound", s.bound == 1),
                ("closed", s.minimum > 1),
            ):
                metrics[method][group + "_" + what] += int(flag)
        signals[method] = flags[20:40]
    for method in ARMS:
        cases = list(zip(signals["agree"], signals[method], strict=True))
        metrics[method]["win"] = cases.count((True, False))
        metrics[method]["loss"] = cases.count((False, True))
    return dict(
        scores=metrics,
        hash=transcript.hexdigest(),
        **{k: t[k] for k in ("owner", "rep", "seed", "quality")},
    )


def summarize(rows):
    def aggregate(group):
        metrics = {m: Counter() for m in ARMS}
        for t in group:
            for m in ARMS:
                metrics[m].update(t["scores"][m])
        return metrics

    part = {
        k: {str(v): aggregate([r for r in rows if r[k] == v]) for v in sorted({t[k] for t in rows})}
        for k in ("seed", "owner")
    }
    totals = aggregate(rows)
    value = totals["agree"]["stale_signal"]
    return dict(
        total=totals,
        n=20 * len(rows),
        split=part,
        primary=all(value > totals[k]["stale_signal"] for k in ("greedy", "bracket")),
        contexts=rows,
    )


def run(path):
    if sha256((ROOT / "rank-v1.txt").read_bytes()).hexdigest() != LOCK:
        raise ValueError("Protocol mismatch")
    data = bank(path)
    out = {}
    for key, group in data.items():
        rows = [evaluate(t, i == 0) for i, t in enumerate(group)]
        out[key] = summarize(rows)
        print(key, len(rows) * 20, "primary", out[key]["primary"], flush=True)
        for m, s in out[key]["total"].items():
            print(
                m,
                *[
                    s[x]
                    for x in (
                        "clean_signal",
                        "stale_signal",
                        "shift_signal",
                        "clean_raw",
                        "stale_raw",
                        "stale_bound",
                        "clean_closed",
                        "stale_closed",
                        "win",
                        "loss",
                    )
                ],
            )
    return dict(
        protocol=LOCK,
        bank=DIGEST,
        results=out,
        primary=all(v["primary"] for v in out.values()),
        fits=3 * (3 + 3 * (8 + 8 + 6)),
        contexts=132,
        paired=2640,
        shifted=2640,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--bank", type=Path, default=BANK)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", type=Path)
    mode.add_argument("--output", type=Path)
    args = p.parse_args()
    actual = json.dumps(run(args.bank), sort_keys=True, separators=(",", ":")) + "\n"
    if args.check:
        if args.check.read_text() != actual:
            raise ValueError("Result differs")
        print("All matched results agree.")
    else:
        with args.output.open("x") as f:
            f.write(actual)
