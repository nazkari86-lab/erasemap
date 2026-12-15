"""Unknown legitimate update length. Replay an intersection-union test."""

import argparse
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path

from erasemap.rank_audit import rank
from erasemap.rank_replay import ARMS, M_BANK, M_HASH, MODES, bank, rows_for, validate
from experiments.run_rank import ROOT
from scripts.verify_rank_oracle import rank as slow_rank


def evaluate(t, arm, slow):
    rows = rows_for(t, arm)
    first, second = rows[:20], rows[80:100]
    digest = sha256()
    counts = Counter()
    examples = {}
    for code, offset, three in [
        ("clean", 20, False),
        ("fault", 40, False),
        ("extra", 60, True),
        ("fault3", 100, True),
    ]:
        for idx, y in enumerate(rows[offset : offset + 20]):
            a, b, c = [rank(q, y, 1) for q in (first, second, first + second)]
            if slow and idx == 0 and (b.original, b.worst) != slow_rank(second, y):
                raise ValueError("Oracle mismatch")
            both = a.unusual and b.unusual
            known = b.unusual if three else a.unusual
            flags = dict(
                single=a.unusual,
                pooled=c.unusual,
                known=known,
                both=both,
                closed=min(a.minimum, b.minimum) > 1,
                gain=both and not a.unusual,
                loss=a.unusual and not both,
                lost_known=known and not both,
                gained_known=both and not known,
            )
            for k, v in flags.items():
                counts[code + "_" + k] += int(v)
            digest.update(bytes([a.worst, b.worst, c.worst, a.minimum, b.minimum]))
            if a.unusual != both:
                examples.setdefault(code, idx + 1)
    return counts, digest.hexdigest(), examples


def group(tables, arm):
    by = {"seed": {}, "owner": {}}
    total = Counter()
    details = []
    for i, t in enumerate(tables):
        metrics, digest, ex = evaluate(t, arm, i == 0)
        total.update(metrics)
        for key, parts in by.items():
            parts.setdefault(str(t[key]), Counter()).update(metrics)
        details.append(
            dict(
                context=i + 1,
                seed=t["seed"],
                owner=t["owner"],
                rep=t["rep"],
                digest=digest,
                examples=ex,
            )
        )
    ok = total["extra_both"] < total["extra_single"] and all(
        total[k + "_known"] and 5 * total[k + "_both"] >= 4 * total[k + "_known"]
        for k in ("fault", "fault3")
    )
    return dict(total=total, primary=ok, split=by, contexts=details)


def run(path):
    if sha256((ROOT / "rank-modes-v1.txt").read_bytes()).hexdigest() != MODES:
        raise ValueError("Mode plan changed")
    out = {}
    for key, tables in bank(path, modes=True).items():
        for t in tables:
            validate(t, modes=True)
        out[key] = {m: group(tables, m) for m in ARMS}
        v = out[key]["agree"]
        print(key, v["primary"], len(tables) * 20, flush=True)
        for c in ("clean", "extra", "fault", "fault3"):
            print(
                c,
                *[v["total"][c + "_" + k] for k in ("single", "pooled", "known", "both", "closed")],
            )
    return dict(
        results=out,
        protocol=MODES,
        bank=M_HASH,
        contexts=132,
        fits=207,
        primary=all(x["agree"]["primary"] for x in out.values()),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--bank", type=Path, default=M_BANK)
    option = parser.add_mutually_exclusive_group(required=True)
    option.add_argument("--check", type=Path)
    option.add_argument("--output", type=Path)
    args = parser.parse_args()
    raw = json.dumps(run(args.bank), sort_keys=True, separators=(",", ":")) + "\n"
    if args.check:
        if raw != args.check.read_text():
            raise ValueError("Modes replay mismatch")
        print("All mode comparisons agree.")
    else:
        with args.output.open("x") as f:
            f.write(raw)
