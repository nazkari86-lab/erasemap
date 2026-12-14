"""Evaluate generalisation to new initializations from a saved CPU label bank."""

from __future__ import annotations

import argparse
import gzip
import json
import random
from hashlib import sha256
from math import comb
from pathlib import Path
from typing import Any

from erasemap.label_design import assess
from erasemap.label_shadow import shadow_plan
from experiments.run_continuation import BASE, compare, read_json
from experiments.run_labels import read_gzip

AMEND = "e0f242f0160f2eb52b96ad43af250c2fb3347dcae5da0c6bd62d2b6d673681f9"
LOCK = "332f4db902dc6756eb35d60495befdd1441251a1a00c59fd5a0998f0d7063aa5"
PLAN = BASE / "labels-transfer-v1.json"
ORACLE = BASE / "results/labels-transfer-torch-v1.json.gz"
BANK_DIGEST = "f4d61caf7aff40a5baea2c532ace47d988edb0b894122b83b5b7b4b2bf82c5a5"
METHODS = ("random", "round_robin", "reset", "shadow", "shadow3")


def uniform_count(clean: list[list[int]], stale: list[int], budget: int = 4) -> tuple[int, int]:
    """Count subsets incompatible with every allowed pattern, by inclusion-exclusion."""
    if not clean or not 1 <= budget <= len(stale):
        raise ValueError("Empty comparison")
    full = comb(len(stale), budget)
    equal = {
        sum(1 << j for j, (x, y) in enumerate(zip(row, stale, strict=True)) if x == y)
        for row in clean
    }
    masks = []
    for m in sorted(equal, key=int.bit_count, reverse=True):
        if m.bit_count() >= budget and not any(m & x == m for x in masks):
            masks.append(m)
    terms: dict[int, int] = {}
    for m in masks:
        delta = {m: 1}
        for key, c in terms.items():
            both = m & key
            if both.bit_count() >= budget:
                delta[both] = delta.get(both, 0) - c
        for key, c in delta.items():
            terms[key] = terms.get(key, 0) + c
            if not terms[key]:
                del terms[key]
    missed = sum(v * comb(m.bit_count(), budget) for m, v in terms.items())
    if not 0 <= missed <= full:
        raise ValueError("Impossible coverage")
    return full - missed, full


def score(r: dict[str, Any]) -> dict[str, Any]:
    clean, stale, shadows = r["clean"], r["stale"], r["shadows"]
    n = 16 if r["dataset"] == "har" else 25
    width = len(clean[0])
    if (
        not 1 <= width <= 8 * n
        or len(clean) != n
        or len(stale) != n
        or len(shadows) != 3 * n
        or any(
            len(row) != width or any(type(x) is not int or x not in range(6) for x in row)
            for row in clean + stale + shadows
        )
    ):
        raise ValueError("Malformed bank")
    orders = r["orders"]
    rnd = list(range(width))
    random.Random(20261214).shuffle(rnd)
    compare(rnd[:16], orders["random"])
    if set(orders) != set(METHODS):
        raise ValueError("Selection methods")
    for key, value in shadow_plan(clean, shadows).items():
        compare(value, orders[key])
    for ids in orders.values():
        if (
            len(ids) != min(width, 16)
            or len(set(ids)) != min(width, 16)
            or any(type(i) is not int or not 0 <= i < width for i in ids)
        ):
            raise ValueError("Invalid order")
    rates = [uniform_count(clean, x, min(4, width)) for x in stale]
    details = {}
    for b in (4, 8, 16):
        scores = {
            name: assess(clean, stale, order[:b])["minimum"] for name, order in orders.items()
        }
        details[str(b)] = scores
    return dict(
        dataset=r["dataset"],
        seed=r["seed"],
        owner=r["owner"],
        arms=n,
        uniform_hits=sum(x for x, y in rates),
        denominator=rates[0][1],
        budgets=details,
        points=width,
    )


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    data = {}
    for budget in ("4", "8", "16"):
        scores = [r["budgets"][budget] for r in rows]
        methods = {}
        for name in METHODS:
            gaps = [g for item in scores for g in item[name]]
            other = [g for item in scores for g in item["round_robin"]]
            methods[name] = dict(
                outside=sum(x > 0 for x in gaps),
                robust=sum(x > 2 for x in gaps),
                wins=sum(x > 0 and y == 0 for x, y in zip(gaps, other, strict=True)),
                losses=sum(y > 0 and x == 0 for x, y in zip(gaps, other, strict=True)),
            )
        data[budget] = methods
    return dict(
        cases=len(rows),
        arms=sum(r["arms"] for r in rows),
        budgets=data,
        expected_uniform4=sum(r["uniform_hits"] / r["denominator"] for r in rows),
    )


def run(path: Path) -> dict[str, Any]:
    spec = read_json(PLAN)
    if (
        sha256(PLAN.read_bytes()).hexdigest() != LOCK
        or sha256((BASE / "labels-shadow-v1.json").read_bytes()).hexdigest() != spec["source"]
    ):
        raise ValueError("Study checksum")
    # The new seed groups have no older run to cross-check. Pin the uncompressed
    # reference including all point orders, labels and case identifiers.
    if sha256(gzip.decompress(path.read_bytes())).hexdigest() != BANK_DIGEST:
        raise ValueError("Transfer reference differs")
    raw = read_gzip(path)
    if (
        set(raw) != {"torch", "protocol", "cases", "amendment"}
        or raw["amendment"] != AMEND
        or sha256((BASE / "labels-transfer-amendment-v1.txt").read_bytes()).hexdigest() != AMEND
        or raw["torch"] != "2.12.0"
        or raw["protocol"] != LOCK
    ):
        raise ValueError("Incorrect oracle")
    seeds = spec["old_seeds"] + spec["new_seeds"]
    expected = [
        (d["key"], s, p)
        for d in read_json(BASE / "stream-v1.json")["datasets"]
        for s in seeds
        for p in d["train"]
    ]
    compare(expected, [(x["dataset"], x["seed"], x["owner"]) for x in raw["cases"]])
    prior = read_json(BASE / "results/labels-design-v1.json")["cases"]
    previous = read_json(BASE / "results/labels-shadow-v1.json")["cases"]
    known = [r for r in raw["cases"] if r["seed"] in spec["old_seeds"]]
    for row, old, sim in zip(known, prior, previous, strict=True):
        for k in ("clean", "stale", "dataset", "seed", "owner"):
            compare(old[k], row[k])
        compare(sim["shadows"], row["shadows"])
        for k in METHODS:
            compare(sim["orders"][k], row["orders"][k])
    rows = [score(r) for r in raw["cases"]]
    report = {}
    for name in ("all", "har", "emg"):
        part = [r for r in rows if name in ("all", r["dataset"])]
        report[name] = {
            phase: summarize([r for r in part if r["seed"] in sub])
            for phase, sub in (
                ("old", spec["old_seeds"]),
                ("new", spec["new_seeds"]),
                *((str(s), [s]) for s in seeds),
            )
        }
    short = [
        {k: r[k] for k in ("dataset", "seed", "owner", "points")} for r in rows if r["points"] < 16
    ]
    return dict(
        amendment=AMEND,
        shortfalls=short,
        schema=spec["schema"],
        protocol=LOCK,
        summary=report,
        cases=rows,
    )


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--oracle", type=Path, default=ORACLE)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", type=Path)
    mode.add_argument("--output", type=Path)
    args = p.parse_args()
    result = run(args.oracle)
    if args.check:
        compare(result, read_json(args.check))
    else:
        with args.output.open("x", encoding="utf-8") as f:
            json.dump(result, f, allow_nan=False, separators=(",", ":"))
            f.write("\n")
    print(json.dumps({k: s["new"] for k, s in result["summary"].items()}, indent=2))


if __name__ == "__main__":
    main()
