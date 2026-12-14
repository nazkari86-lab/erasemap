"""Recompute the follow-up from rounded predictions and the fixed protocol."""

import argparse
import json
from hashlib import sha256
from pathlib import Path

from erasemap.consensus import HAND, OWNERS, guaranteed, trace
from erasemap.consensus_grid import BANK, BANK_HASH, LOCK, SEEDS, plans, records
from erasemap.gap_audit import assess
from experiments.run_consensus import BASE, bits, require
from scripts.verify_gap_witness import minimum
from scripts.verify_probe_radius import radius


def verify(record):
    t, m = record["table"], record["meta"]
    clean = t[:16]
    require(len(t) == 80)
    out = {k: record[k] for k in ("first", "seed", "user", "quality")}
    out.update(collapsed=8 - len(set(m["ids"][:8])), solved=m["solved"], preferred=m["preferred"])
    for k, p in plans(clean, t[16:64], m).items():
        robust, hits, calls, pairs = [], [], [], []
        matrix = [[r[j] for j in p.points] for r in clean]
        for original in matrix:
            # A fixed plan has no routing. All prefixes are bounded by the final distance.
            for pos in range(-1, 8):
                for delta in range(1, 5) if pos >= 0 else (0,):
                    trial = [(y + delta * (pos == i)) % 5 for i, y in enumerate(original)]
                    require(sum(x != y for x, y in zip(original, trial, strict=True)) <= 1)
        for row in t[64:]:
            a = guaranteed(p, clean, row)
            pts, y, d = trace(p, clean, row)
            r = radius(clean, row, p.ask, 8, 5)
            require(a == (r == 2) and (min(d) > 1) == (r > 0))
            sub = [q[: len(y)] for q in matrix]
            verdict = assess(y, sub, 1, complete=True)
            require(verdict.distances == d and verdict.witness == minimum(y, sub, 1))
            n = sum(row[p.points[j]] == row[p.points[j + 1]] for j in range(0, 2 * p.pairs, 2))
            require(n < 3 or a)
            robust.append(a)
            hits.append(r > 0)
            calls.append(len(pts))
            pairs.append(n)
        out[k] = dict(
            robust=bits(robust), observed=bits(hits), calls=calls, pairs=pairs, planned=p.pairs
        )
    return out


def run(path):
    require(sha256((BASE / "consensus-grid-v1.txt").read_bytes()).hexdigest() == LOCK)
    require(sha256((BASE / "hand-postures.zip").read_bytes()).hexdigest() == HAND)
    cases = [verify(record) for record in records(path)]
    methods = ("old", "bracket", "common", "union")

    def count(k, part):
        return sum(x[k]["robust"].count("1") for x in part)

    by = {
        prop: {
            str(v): {k: count(k, [r for r in cases if r[prop] == v]) for k in methods} for v in keys
        }
        for prop, keys in (("user", OWNERS), ("seed", SEEDS))
    }
    totals = {}
    a = "".join(x["common"]["robust"] for x in cases)
    for k in methods:
        b = "".join(x[k]["robust"] for x in cases)
        totals[k] = dict(
            two=sum(x[k]["robust"][:8].count("1") for x in cases),
            three=sum(x[k]["robust"][8:].count("1") for x in cases),
            hits=count(k, cases),
            observed=sum(x[k]["observed"].count("1") for x in cases),
            calls=sum(sum(x[k]["calls"]) for x in cases),
            three_pairs=sum(n >= 3 for x in cases for n in x[k]["pairs"]),
            four_planned=sum(x[k]["planned"] == 4 for x in cases),
            only_common=sum(i > j for i, j in zip(a, b, strict=True)),
            only_other=sum(i < j for i, j in zip(a, b, strict=True)),
        )
    success = all(
        totals["common"][s] > totals[k][s] for s in ("two", "three") for k in ("old", "bracket")
    )
    return dict(
        protocol=LOCK,
        archive=HAND,
        bank=BANK_HASH,
        arms=len(cases) * 16,
        clean_histories_per_method=len(cases) * 16 * 33,
        correct=sum(x["quality"] for x in cases[::8]),
        samples=32000,
        collapsed=sum(x["collapsed"] > 0 for x in cases),
        solved=sum(x["solved"] for x in cases),
        preferred=sum(x["preferred"] for x in cases),
        success=success,
        totals=totals,
        by=by,
        cases=cases,
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--bank", type=Path, default=BANK)
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument("--check", type=Path)
    actions.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = run(args.bank)
    wire = json.dumps(result, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
    if args.check:
        require(wire.encode() == args.check.read_bytes())
    else:
        with args.output.open("x") as f:
            f.write(wire)
    print(result["totals"], result["success"])


if __name__ == "__main__":
    main()
