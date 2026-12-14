"""Replay class-only two-stage audits, including all single substitutions."""

from __future__ import annotations

import argparse
import gzip
import json
import random
from collections import Counter
from hashlib import sha256
from pathlib import Path

from erasemap.adaptive_labels import Router
from erasemap.label_policy import BUDGETS
from erasemap.label_shadow import shadow_plan
from experiments.run_continuation import BASE, compare, read_json
from experiments.run_label_transfer import BANK_DIGEST, METHODS, ORACLE
from experiments.run_labels import read_gzip

NEW = BASE / "results/digits-torch-v1.json.gz"
LOCK = BASE / "adaptive-labels-v1.txt"
FAULTS = ("both", "first", "second", "clock", "full", "two_clean")
DIGEST = "0d7b054fea010270e9b3f06411c654c5e59547732ad626381980baffe0a23fb0"


def edge(clean, proxies, limit):
    # Greedy expected elimination of cross-class edges under a uniform prior.
    # The cost is proportional to sum_y (c_y+s_y)*c_y*s_y.
    n = len(clean)
    masks = []
    for col in zip(*clean, *proxies, strict=True):
        bins = {}
        for i, y in enumerate(col):
            bins[y] = bins.get(y, 0) | (1 << i)
        masks.append(bins)
    allowed = (1 << n) - 1
    cache = {}

    def detect(row):
        remaining = (1 << (n + len(proxies))) - 1
        used = 0
        for i in range(1, limit + 1):
            key = remaining, used
            if key not in cache:

                def cost(j, remaining=remaining):
                    score = split = 0
                    for mask in masks[j].values():
                        c = (mask & remaining & allowed).bit_count()
                        s = (mask & remaining & ~allowed).bit_count()
                        score += c * s * (c + s)
                        split += c * c
                    return score, split, j

                cache[key] = min((j for j in range(len(masks)) if not (used >> j & 1)), key=cost)
            j = cache[key]
            used |= 1 << j
            remaining &= masks[j].get(row[j], 0)
            if not remaining & allowed:
                return i
        return 0

    return detect


def fixed(clean, row, ids, t):
    end = 0
    for legal in clean:
        need = 1 + 2 * t
        for k, j in enumerate(ids, 1):
            need -= legal[j] != row[j]
            if need == 0:
                end = max(end, k)
                break
        else:
            return 0
    return end


def evaluate(r):
    digits = r["dataset"] == "digits"
    n = 25 if r["dataset"] == "emg" else 16
    classes = 10 if digits else 6
    clean, shadows, orders = r["clean"], r["shadows"], r["orders"]
    width = len(clean[0])
    limit = min(16, width)
    if (
        len(clean) != n
        or len(shadows) != 3 * n
        or not 1 <= width <= 8 * n
        or set(orders) != set(METHODS)
    ):
        raise ValueError("Invalid bank")
    for ids in orders.values():
        if (
            len(ids) != limit
            or len(set(ids)) != limit
            or any(type(j) is not int or j not in range(width) for j in ids)
        ):
            raise ValueError("Invalid order")
    rng = list(range(width))
    random.Random(20261214).shuffle(rng)
    compare(rng[:limit], orders["random"])
    for name, order in shadow_plan(clean, shadows).items():
        compare(order, orders[name])
    faults = r["faults"] if digits else {"both": r["stale"]}
    if set(faults) != (set(FAULTS) if digits else {"both"}) or any(
        len(xs) != n for xs in faults.values()
    ):
        raise ValueError("Missing cases")
    case = {key: r[key] for key in ("dataset", "seed", "owner")}
    case.update(width=width, n=n)
    if digits:
        compare([300, 5 * ((3823 - r["removed"] + 63) // 64)], r["steps"])
        compare(239 if r["owner"] <= 15 else 238, r["removed"])
        if type(r["correct"]) is not int or r["correct"] not in range(1798):
            raise ValueError("Test quality")
        case.update(correct=r["correct"])
    for t, mode in enumerate(("exact", "one")):
        router = Router(clean, shadows, classes, orders["shadow3" if t else "shadow"][:2], t)
        ec = edge(clean, shadows, limit)
        if any(router.run(row.__getitem__, 16)["detected"] for row in clean):
            raise ValueError("Rejected an authorized continuation")
        result = {}
        for name, rows in faults.items():
            hits = {"route": [router.guarantee(row) for row in rows]}
            if not t:
                hits["edge"] = [ec(row) for row in rows]
            for key, ids in orders.items():
                hits[key] = [fixed(clean, row, ids, t) for row in rows]
            hits["bank"] = [int(bool(fixed(clean, row, range(width), t))) for row in rows]
            if any(
                h and not ok
                for method in hits.values()
                for h, ok in zip(method, hits["bank"], strict=True)
            ):
                raise ValueError("Impossible detection")
            result[name] = hits
        case[mode] = result
    return case


def summarize(rows):
    summary = {}
    for dataset in ("har", "emg", "digits"):
        group = [r for r in rows if r["dataset"] == dataset]
        d = {"cases": len(group), "n": sum(r["n"] for r in group)}
        if dataset == "digits":
            d.update(correct=sum(r["correct"] for r in group), tested=1797 * len(group))
        for mode in ("exact", "one"):
            d[mode] = {}
            for fault in group[0][mode]:
                results = {}
                for budget in BUDGETS:
                    stats = {
                        k: Counter(hits=0, wins=0, losses=0, positive=0, negative=0)
                        for k in group[0][mode][fault]
                    }
                    for r in group:
                        methods = r[mode][fault]
                        route = [0 < x <= budget for x in methods["route"]]
                        for key, values in methods.items():
                            sel = [0 < x <= budget for x in values]
                            w = sum(a and not b for a, b in zip(route, sel, strict=True))
                            lost = sum(b and not a for a, b in zip(route, sel, strict=True))
                            stats[key].update(
                                hits=sum(sel),
                                wins=w,
                                losses=lost,
                                positive=int(w > lost),
                                negative=int(w < lost),
                            )
                    results[str(budget)] = {k: dict(v) for k, v in stats.items()}
                d[mode][fault] = results
        summary[dataset] = d
    return summary


def run(path):
    def digest(p):
        return sha256(gzip.decompress(p.read_bytes())).hexdigest()

    if (
        digest(ORACLE) != BANK_DIGEST
        or sha256((BASE / "optdigits.zip").read_bytes()).hexdigest() != DIGEST
    ):
        raise ValueError("Reference changed")
    a, b = read_gzip(ORACLE), read_gzip(path)
    if b["data"] != DIGEST or b["torch"] != "2.12.0" or len(a["cases"]) != 308:
        raise ValueError("Dataset or generator")
    compare(
        [[seed, i, "digits"] for seed in (307, 401, 503, 601) for i in range(1, 17)],
        [[r["seed"], r["owner"], r["dataset"]] for r in b["cases"]],
    )
    rows = [evaluate(r) for r in a["cases"] + b["cases"]]
    return dict(
        protocol=sha256(LOCK.read_bytes()).hexdigest(),
        old=BANK_DIGEST,
        new=digest(path),
        summary=summarize(rows),
        cases=rows,
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--bank", type=Path, default=NEW)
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
    for name, d in data["summary"].items():
        print(name, d["n"], "cases of old moments")
        for mode, b in (("exact", "4"), ("one", "16")):
            print(mode, b, {k: v["hits"] for k, v in d[mode]["both"][b].items()})


if __name__ == "__main__":
    main()
