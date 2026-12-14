"""Quantify the value of one bit after an authorized step. No training required."""

from __future__ import annotations

import argparse
import gzip
import json
from hashlib import sha256
from math import comb
from pathlib import Path

from erasemap.adaptive_labels import Router
from erasemap.label_shadow import shadow_plan
from erasemap.step_marker import conflicts_for, optimize, separated
from experiments.run_continuation import BASE, compare, read_json
from experiments.run_labels import read_gzip

LOCK = BASE / "step-marker-v1.txt"
BANK = BASE / "results/speech-torch-v1.json.gz"
HASH = "3c8c83404289c49631605421830872be337d92d887e61798385aacbe9423010d"
MODES = {"one8": (1, 8), "exact4": (0, 4), "one16": (1, 16)}
FAULTS = ("both", "first", "second", "clock")
N = 16
TOTAL = comb(15, 7)


def average(conflicts):
    # Number of balanced assignments that resolve this event for fixed x[0]=0.
    # Condition on the bit of the fault ID, choose 7 matching IDs out of 15.
    return sum(comb(15 - len(js), 7) for i, js in conflicts if i not in js)


def bits_of(values):
    return "".join("1" if x else "0" for x in values)


def replan(clean, proxies, rows, code, t, b):
    """A separate baseline allowed to use its marker to redesign the queries."""
    hits = [False] * N
    for bit in (0, 1):
        group = [j for j, v in enumerate(code) if v == bit]
        allowed = [clean[j] for j in group]
        shadow = [proxies[k * N + j] for k in range(3) for j in group]
        prefix = shadow_plan(allowed, shadow)["shadow3" if t else "shadow"][:2]
        plan = Router(allowed, shadow, 10, prefix, t)
        for i in group:
            hits[i] = 0 < plan.guarantee(rows[i]) <= b
    return bits_of(hits)


def score(r):
    clean, s = r["clean"], r["shadows"]
    if len(clean) != N or len(s) != 3 * N or any(len(r[k]) != N for k in FAULTS):
        raise ValueError("Missing continuations")
    if not 1 <= len(clean[0]) <= 128 or len(r["outside"]) != 8:
        raise ValueError("Probe bank or stress control")
    if type(r["correct"]) is not int or not 0 <= r["correct"] <= 2200:
        raise ValueError("Invalid quality")
    compare(413 if r["block"] < 8 else 412, r["removed"])
    orders = shadow_plan(clean, s)
    result = {k: r[k] for k in ("seed", "block", "correct", "removed")}
    result["width"] = len(clean[0])
    for key, (t, b) in MODES.items():
        plan = Router(clean, s, 10, orders["shadow3" if t else "shadow"][:2], t)
        proxy = conflicts_for(plan, s, b)
        selection = optimize(N, proxy, balanced=True)
        edges = [(i, (j,)) for i, js in proxy if i not in js for j in js]
        codes = dict(
            none=[0] * N,
            steps=[i // 8 for i in range(N)],
            parity=[i % 2 for i in range(N)],
            pair=optimize(N, edges, balanced=True).bits,
            marker=selection.bits,
            full=list(range(N)),
        )
        # The full identifier uses four trusted bits. Only now inspect faults.
        item = dict(code=bits_of(selection.bits), proxy_score=selection.score, ties=selection.ties)
        for typ in FAULTS:
            d = conflicts_for(plan, r[typ], b)
            stats = {k: bits_of(separated(d, v)) for k, v in codes.items()}
            stats["random_sum"] = average(d)
            stats["oracle"] = optimize(N, d, balanced=True).score
            compare(stats["none"], bits_of(0 < plan.guarantee(row) <= b for row in r[typ]))
            if (
                not stats["none"].count("1")
                <= stats["marker"].count("1")
                <= stats["oracle"]
                <= stats["full"].count("1")
            ):
                raise ValueError("Monotonicity")
            if typ == "both":
                for kind in ("steps", "marker"):
                    stats["route_" + kind] = replan(clean, s, r[typ], codes[kind], t, b)
                # Excluding eight legal continuations gives a deliberately incomplete menu.
                stats["two_omitted"] = sum(
                    all(j >= 8 for j in js) for _, js in conflicts_for(plan, clean, b)[8:]
                )
            item[typ] = stats
        control = conflicts_for(plan, clean, b)
        if any(separated(control, codes["marker"])):
            raise ValueError("False alarm on an authorized arm")
        item["bad_marker"] = sum(
            all(selection.bits[j] == selection.bits[i] for j in js) for i, js in control
        )
        outside = conflicts_for(plan, r["outside"] * 2, b)[:8]
        item["unknown_pair"] = sum(not js for _, js in outside)
        result[key] = item
    return result


def aggregate(rows):
    totals = {}
    for mode in MODES:
        items = [row[mode] for row in rows]
        summary = {k: sum(r[k] for r in items) for k in ("bad_marker", "unknown_pair")}
        for typ in FAULTS:
            stats = [item[typ] for item in items]
            out = {}
            for k, val in stats[0].items():
                if type(val) is int:
                    out[k] = sum(r[k] for r in stats)
                    continue
                hits = wins = losses = positive = negative = 0
                for r in stats:
                    hits += r[k].count("1")
                    positive += r["marker"].count("1") > r[k].count("1")
                    negative += r["marker"].count("1") < r[k].count("1")
                    for x, y in zip(r["marker"], r[k], strict=True):
                        wins += x > y
                        losses += x < y
                out[k] = dict(
                    hits=hits, wins=wins, losses=losses, positive=positive, negative=negative
                )
            summary[typ] = out
        totals[mode] = summary
    return totals


def run(path):
    if sha256((BASE / "spoken-arabic-digit.zip").read_bytes()).hexdigest() != HASH:
        raise ValueError("Speech data")
    packet = read_gzip(path)
    if packet["torch"] != "2.12.0" or packet["data"] != HASH:
        raise ValueError("Generator or archive")
    compare(
        [[s, i, "speech"] for s in (719, 809, 907, 1009) for i in range(16)],
        [[r["seed"], r["block"], r["dataset"]] for r in packet["cases"]],
    )
    rows = [score(r) for r in packet["cases"]]
    return dict(
        protocol=sha256(LOCK.read_bytes()).hexdigest(),
        data=sha256(gzip.decompress(path.read_bytes())).hexdigest(),
        codes=TOTAL,
        n=len(rows) * N,
        correct=sum(r["correct"] for r in rows),
        tested=2200 * len(rows),
        summary=aggregate(rows),
        cases=rows,
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--bank", type=Path, default=BANK)
    arg = p.add_mutually_exclusive_group(required=True)
    arg.add_argument("--output", type=Path)
    arg.add_argument("--check", type=Path)
    args = p.parse_args()
    data = run(args.bank)
    if args.check:
        compare(read_json(args.check), data)
    else:
        with args.output.open("x") as f:
            json.dump(data, f, separators=(",", ":"))
            f.write("\n")
    print("Speech", data["correct"], "/", data["tested"])
    for m, r in data["summary"].items():
        print(
            m,
            {
                k: v["hits"] if type(v) is dict else v / TOTAL if k == "random_sum" else v
                for k, v in r["both"].items()
            },
            r["bad_marker"],
            r["unknown_pair"],
        )


if __name__ == "__main__":
    main()
