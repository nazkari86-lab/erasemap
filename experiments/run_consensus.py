"""Rescore all pre-registered hand postures with an independent exhaustive path checker."""

import argparse
import json
from hashlib import sha256
from pathlib import Path
from statistics import median

from erasemap.consensus import (
    BANK,
    BANK_HASH,
    HAND,
    LOCK,
    NAMES,
    OWNERS,
    PRIMARY,
    SEEDS,
    guaranteed,
    plans,
    records,
    trace,
)
from erasemap.gap_audit import assess
from scripts.verify_gap_witness import minimum
from scripts.verify_probe_radius import radius

BASE = Path(__file__).resolve().parents[1] / "benchmark"


def require(ok):
    if not ok:
        raise ValueError("Verification mismatch")


def bits(values):
    return "".join("1" if x else "0" for x in values)


def verify(row):
    t, m = row["table"], row["meta"]
    clean = t[:8]
    out = {k: row[k] for k in ("user", "seed", "quality")}
    out.update(
        first_batch=row["first"], solved=m["solved"], preferred=m["preferred"], base=m["base"]
    )
    require(len(t) == 72 and len(row["rounded"]) == 16)
    for k, p in plans(clean, t[8:32], m).items():
        guaranteed_hits, observed, counts, sizes = [], [], [], []
        for x in t[32:40]:
            a = guaranteed(p, clean, x)
            points, y, dist = trace(p, clean, x)
            matrix = [[r[i] for i in points] for r in clean]
            check = radius(clean, x, p.ask, 8, 5)
            require(a == (check == 2) and (min(dist) >= 2) == (check > 0))
            require(len({m["ids"][i] for i in points}) == len(points) <= 8)
            verdict = assess(y, matrix, 1, complete=True)
            require(verdict.witness == minimum(y, matrix, 1))
            require(verdict.distances == dist)
            guaranteed_hits.append(a)
            observed.append(check > 0)
            counts.append(len(y))
            sizes.append(len(verdict.witness or []))
        # All clean trials and all single changes, including errors in the routing prefix.
        for original in clean:
            for step in range(-1, 8):
                for delta in range(1, 5) if step >= 0 else (0,):
                    answers = []
                    seen = set()
                    for turn in range(8):
                        q = p.order(tuple(answers))[turn]
                        require(m["ids"][q] not in seen)
                        seen.add(m["ids"][q])
                        answers.append((original[q] + delta * (turn == step)) % 5)
                    require(
                        sum(
                            original[j] != y
                            for j, y in zip(p.order(tuple(answers)), answers, strict=True)
                        )
                        <= 1
                    )
            require(not guaranteed(p, clean, original))
        item = dict(
            hits=bits(guaranteed_hits),
            observed=bits(observed),
            calls=counts,
            evidence=sizes,
            pairs=p.pairs,
        )
        for name, start in (("first", 40), ("second", 48), ("clock", 56)):
            item[name] = bits(guaranteed(p, clean, x) for x in t[start : start + 8])
        item["outside"] = bits(min(trace(p, clean, x)[2]) >= 2 for x in t[64:72])
        item["rounded"] = bits(guaranteed(p, row["rounded"][:8], x) for x in row["rounded"][8:])

        def collapse(x, p=p):
            ids = p.order(tuple(x[j] for j in p.order(())[:2]))
            return len(set(m["rounded_ids"][i] for i in ids)) < 8

        item["collapsed"] = bits(collapse(x) for x in row["rounded"][8:])
        out[k] = item
    return out


def tally(rows):
    summary = {}
    for k in NAMES:
        val = {
            name: sum(x[k][name].count("1") for x in rows)
            for name in ("hits", "observed", "first", "second", "clock", "outside", "rounded")
        }
        val.update(
            calls=sum(sum(x[k]["calls"]) for x in rows),
            witnesses=sum(sum(x[k]["evidence"]) for x in rows),
            collapsed=sum(x[k]["collapsed"].count("1") for x in rows),
            four_pairs=sum(x[k]["pairs"] == 4 for x in rows),
        )
        a = "".join(x["common"]["hits"] for x in rows)
        b = "".join(x[k]["hits"] for x in rows)
        val["only_common"] = sum(i > j for i, j in zip(a, b, strict=True))
        val["only_other"] = sum(i < j for i, j in zip(a, b, strict=True))
        summary[k] = val
    return summary


def run(path):
    require(sha256((BASE / "consensus-v1.txt").read_bytes()).hexdigest() == LOCK)
    require(sha256((BASE / "hand-postures.zip").read_bytes()).hexdigest() == HAND)
    source = records(path)
    rows = []
    for i, r in enumerate(source):
        rows.append(verify(r))
        if (i + 1) % 64 == 0:
            print("Проверено условий", i + 1, flush=True)
    totals = tally(rows)
    print(json.dumps(totals, ensure_ascii=False), flush=True)
    by = {}
    margins = {}
    for prop, keys in (("user", OWNERS), ("seed", SEEDS)):
        by[prop] = {
            str(v): {k: sum(x[k]["hits"].count("1") for x in rows if x[prop] == v) for k in NAMES}
            for v in keys
        }
        margins[prop] = {
            k: min(
                totals["common"]["hits"] - row["common"] - totals[k]["hits"] + row[k]
                for row in by[prop].values()
            )
            for k in PRIMARY
        }
    win = all(totals["common"]["hits"] > totals[k]["hits"] for k in PRIMARY)
    win = win and min(d for m in margins.values() for d in m.values()) > 0
    widths = {
        k: median(w for r in source for w in r["meta"][k]) for k in ("bracket", "raw", "common")
    }
    return dict(
        protocol=LOCK,
        archive=HAND,
        bank=BANK_HASH,
        arms=len(rows) * 8,
        clean_histories_per_method=len(rows) * 8 * 33,
        correct=sum(r["quality"] for r in rows[::8]),
        samples=32000,
        widths=widths,
        solved=sum(r["solved"] for r in rows),
        preferred=sum(r["preferred"] for r in rows),
        totals=totals,
        by=by,
        margins=margins,
        success=win,
        cases=rows,
    )


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--bank", type=Path, default=BANK)
    outputs = p.add_mutually_exclusive_group(required=True)
    outputs.add_argument("--output", type=Path)
    outputs.add_argument("--check", type=Path)
    args = p.parse_args()
    result = run(args.bank)
    wire = json.dumps(result, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
    if args.check:
        require(wire.encode() == args.check.read_bytes())
    else:
        with args.output.open("x") as file:
            file.write(wire)
    print("Условие выполнено" if result["success"] else "Условие не выполнено")


if __name__ == "__main__":
    main()
