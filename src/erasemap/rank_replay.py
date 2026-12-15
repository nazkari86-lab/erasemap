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
MODES = "6b3aed6e979639208733d27037e5512f98fbdc3516633bbeb239c50519f13df0"
M_HASH = "e8c53a36490bcd0e1491a90f6dffedb0818a10ff793e75edd7d22f58d298f6cd"
M_BANK = Path(__file__).with_name("rank-modes-v1.json.gz")
OWNERS = {"hand": (0, 1, 2, 5, 6, 8, 9, 10), "digits": tuple(range(8)), "speech": tuple(range(6))}
SEEDS = (2411, 2423, 2441)
ARMS = ("plain", "bracket", "greedy", "agree")
FIELDS = ("dataset", "context", "example")
SETS = ("clean", "stale", "shift")


@cache
def bank(path: Path = BANK, *, modes: bool = False) -> dict[str, list[dict[str, Any]]]:
    digest, protocol, seeds = (
        (M_HASH, MODES, (2459, 2473, 2503)) if modes else (DIGEST, LOCK, SEEDS)
    )
    raw = gzip.decompress(path.read_bytes())
    if sha256(raw).hexdigest() != digest:
        raise ValueError("Changed answers")
    obj = json.loads(raw)
    if obj["protocol"] != protocol or obj["torch"] != "2.12.0":
        raise ValueError("Changed study")
    wanted = [(k, s, i, r) for k, ids in OWNERS.items() for s in seeds for i in ids for r in (0, 1)]
    rows = obj["rows"]
    if [(t["name"], t["seed"], t["owner"], t["rep"]) for t in rows] != wanted:
        raise ValueError("Missing study contexts")
    return {k: [t for t in rows if t["name"] == k] for k in OWNERS}


def validate(t: dict[str, Any], *, modes: bool = False) -> None:
    plans = choose(t["design"], t["pool"])
    if plans != t["selected"] or any(len(set(v)) != 8 for v in plans.values()):
        raise ValueError("Selection mismatch")
    width = len({j for points in plans.values() for j in points})
    if len(t["samples"]) != (120 if modes else 80) or any(
        len(row) != width for row in t["samples"]
    ):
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


def compare(groups: list[list[list[int]]], observed: list[int], errors: int) -> dict[str, Any]:
    if not 1 <= len(groups) <= 2 or sum(map(len, groups)) > 255:
        raise ValueError("Expected one or two calibration groups")
    results = [result(rows, observed, errors) for rows in groups]
    return dict(
        ranks=results,
        status="UNUSUAL" if all(r["status"] == "UNUSUAL" for r in results) else "INCONCLUSIVE",
    )


def inspect_case(fields: dict[str, str]) -> dict[str, Any]:
    key = fields.get("dataset", "")
    if (
        set(fields) != set(FIELDS)
        or type(key) is not str
        or key not in OWNERS
        or fields["context"] not in map(str, range(1, len(OWNERS[key]) * 6 + 1))
        or fields["example"] not in map(str, range(1, 21))
    ):
        raise ValueError("Invalid request")
    t = bank(M_BANK, modes=True)[key][int(fields["context"]) - 1]
    validate(t, modes=True)
    idx = int(fields["example"]) - 1
    rows = rows_for(t, "agree")
    calibration = [rows[:20], rows[80:100]]
    trials = []
    for j, state in [(20, "clean"), (60, "extra"), (40, "stale"), (100, "stale_extra")]:
        obs = rows[j + idx]
        trials.append(dict(state=state, observed=obs, **compare(calibration, obs, 1)))
    return dict(
        schema="erasemap.rank.v1",
        fields=fields,
        bank=M_HASH,
        calibration=calibration,
        trials=trials,
        owner=t["owner"],
        seed=t["seed"],
        rep=t["rep"],
        quality=t["quality"],
    )
