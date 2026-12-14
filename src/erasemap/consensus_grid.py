"""Frozen menu of legitimate histories at a declared input precision."""

import gzip
import json
from functools import cache
from hashlib import sha256
from pathlib import Path
from typing import Any

from erasemap.consensus import HAND, OWNERS, Plan, _select
from erasemap.label_shadow import shadow_plan

LOCK = "afa1639e028d670292ca9951d5a048b46911df4b958217a4f4b40aba2e52de31"
SEEDS = (2309, 2333, 2347, 2357)


def plans(
    clean: list[list[int]], proxies: list[list[int]], meta: dict[str, Any]
) -> dict[str, Plan]:
    ids = meta["ids"]
    end = meta["base"]
    unique = list(dict.fromkeys(ids))
    if len(clean) != 16 or len(proxies) != 48 or len(unique) < 8:
        raise ValueError("Incomplete grid")
    if any(len(row) != len(ids) for row in clean + proxies):
        raise ValueError("Wrong grid width")
    old = Plan(tuple(dict.fromkeys(ids[:end]))[:8])
    out = {"old": old}
    for name in ("bracket", "common"):
        start = end
        end += 2 * meta[name]
        pairs = [(i, i + 1) for i in range(start, end, 2)]
        for i, j in pairs:
            if clean[0][i] == clean[0][j] or any(
                r[i] != clean[0][i] or r[j] != clean[0][j] for r in clean
            ):
                raise ValueError("Grid endpoints lack consensus")
        out[name] = _select(pairs, proxies, ids, old, True)
    c, s = ([[row[j] for j in unique] for row in bank] for bank in (clean, proxies))
    order = shadow_plan(c, s)["shadow3"]
    out["union"] = Plan(tuple(unique[j] for j in order[:8]))
    if end != len(ids) or any(len({ids[j] for j in p.points}) != 8 for p in out.values()):
        raise ValueError("Need eight unique requests after rounding")
    return out


BANK_HASH = "4fa20a2d40c36d696f7e364c3dcf51d8ee0e498162ed50aeedc2768c796c86fd"
BANK = Path(__file__).with_name("consensus-grid-v1.json.gz")


@cache
def records(path: Path = BANK) -> list[dict[str, Any]]:
    raw = gzip.decompress(path.read_bytes())
    if sha256(raw).hexdigest() != BANK_HASH:
        raise ValueError("Changed rounded study")
    study = json.loads(raw)
    rows: list[dict[str, Any]] = study["rows"]
    keys = [(seed, owner, i) for seed in SEEDS for owner in OWNERS for i in range(8)]
    if (study["protocol"], study["archive"], study["torch"]) != (LOCK, HAND, "2.12.0") or [
        (r["seed"], r["user"], r["first"]) for r in rows
    ] != keys:
        raise ValueError("Incomplete grid design")
    return rows
