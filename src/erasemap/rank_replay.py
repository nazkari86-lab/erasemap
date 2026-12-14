"""Replay frozen matched continuations or assess a trusted sample of runs."""

from __future__ import annotations

import gzip
import json
from functools import cache
from hashlib import sha256
from pathlib import Path
from typing import Any

from erasemap.rank_audit import rank
from erasemap.rank_plan import choose

LOCK = "b71bd3db27ab3b85260965bbe70d291b92b07580486b643b6cf89d56f4e3f18e"
DIGEST = "17582f0c55e60033d197b9df86f4ee694312a5705a2bad3e218f9f20c6989fb9"
BANK = Path(__file__).with_name("rank-v1.json.gz")
OWNERS = {"hand": (0, 1, 2, 5, 6, 8, 9, 10), "digits": tuple(range(8)), "speech": tuple(range(6))}
SEEDS = (2411, 2423, 2441)
ARMS = ("plain", "bracket", "greedy", "agree")
FIELDS = ("dataset", "context", "example")
SETS = ("clean", "stale", "shift")


@cache
def bank(path: Path = BANK) -> dict[str, list[dict[str, Any]]]:
    raw = gzip.decompress(path.read_bytes())
    if sha256(raw).hexdigest() != DIGEST:
        raise ValueError("Changed answers")
    obj = json.loads(raw)
    if obj["protocol"] != LOCK or obj["torch"] != "2.12.0":
        raise ValueError("Changed study")
    wanted = [(k, s, i, r) for k, ids in OWNERS.items() for s in SEEDS for i in ids for r in (0, 1)]
    rows = obj["rows"]
    if [(t["name"], t["seed"], t["owner"], t["rep"]) for t in rows] != wanted:
        raise ValueError("Missing study contexts")
    return {k: [t for t in rows if t["name"] == k] for k in OWNERS}


def validate(t: dict[str, Any]) -> None:
    plans = choose(t["design"], t["pool"])
    if plans != t["selected"] or any(len(set(v)) != 8 for v in plans.values()):
        raise ValueError("Selection mismatch")
    width = len({j for points in plans.values() for j in points})
    if len(t["samples"]) != 80 or any(len(row) != width for row in t["samples"]):
        raise ValueError("Bad experiment shape")


def rows_for(t: dict[str, Any], method: str) -> list[list[int]]:
    subset = sorted({j for p in t["selected"].values() for j in p})
    cols = [subset.index(j) for j in t["selected"][method]]
    return [[row[j] for j in cols] for row in t["samples"]]


def result(reference: list[list[int]], candidate: list[int], errors: int) -> dict[str, Any]:
    r = rank(reference, candidate, errors)
    if len(reference) < 19:
        raise ValueError("Need at least 19 calibration runs")
    return dict(
        original=r.original,
        worst=r.worst,
        total=r.total,
        minimum=r.minimum,
        replacement=list(r.replacement) if r.replacement else None,
        errors=errors,
        status="UNUSUAL" if r.unusual else "INCONCLUSIVE",
    )


def inspect_case(fields: dict[str, str]) -> dict[str, Any]:
    key = fields.get("dataset", "")
    if (
        set(fields) != set(FIELDS)
        or key not in OWNERS
        or fields["context"] not in map(str, range(1, len(OWNERS[key]) * 6 + 1))
        or fields["example"] not in map(str, range(1, 21))
    ):
        raise ValueError("Invalid request")
    t = bank()[key][int(fields["context"]) - 1]
    validate(t)
    idx = int(fields["example"]) - 1
    methods = {}
    for method in ARMS:
        rows = rows_for(t, method)
        outcomes = []
        for j, state in enumerate(SETS, 1):
            obs = rows[j * 20 + idx]
            outcomes.append(dict(state=state, observed=obs, **result(rows[:20], obs, 1)))
        methods[method] = dict(calibration=rows[:20], outcomes=outcomes)
    return dict(
        schema="erasemap.rank.v1",
        fields=fields,
        bank=DIGEST,
        methods=methods,
        owner=t["owner"],
        seed=t["seed"],
        rep=t["rep"],
        quality=t["quality"],
    )
