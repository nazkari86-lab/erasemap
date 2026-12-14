"""Select distinct requests without consulting any labels from the candidate."""

from __future__ import annotations

import gzip
import json
from dataclasses import dataclass
from functools import cache
from hashlib import sha256
from pathlib import Path
from typing import Any

from erasemap.adaptive_labels import Router
from erasemap.gap_audit import design
from erasemap.label_design import choose

History = tuple[tuple[int, int], ...]
SEEDS = (2203, 2221, 2237, 2267)
OWNERS = (0, 1, 2, 5, 6, 8, 9, 10)
NAMES = ("fixed", "route", "raw", "bracket", "first", "common", "pooled", "routed")
PRIMARY = ("fixed", "route", "raw", "bracket")


@dataclass(frozen=True)
class Plan:
    points: tuple[int, ...]
    router: Router | None = None
    pairs: int = 0

    def order(self, answers: tuple[int, ...]) -> tuple[int, ...]:
        if self.router is None:
            return self.points
        if len(answers) < 2:
            return tuple(self.points[k] for k in self.router.prefix)
        return tuple(self.points[k] for k in self.router.route(answers[:2])[:8])

    def ask(self, history: History) -> int:
        return self.order(tuple(y for _, y in history[:2]))[len(history)]


def _base(clean: list[list[int]], proxies: list[list[int]], ids: list[int]) -> tuple[Plan, Plan]:
    c, s = ([[row[j] for j in ids] for row in bank] for bank in (clean, proxies))
    router, order = design(c, s)
    # For the first two answers use the ordered prefix, then map local IDs back.
    return Plan(tuple(ids[j] for j in order[:8])), Plan(tuple(ids), router)


def _select(
    pairs: list[tuple[int, int]],
    proxies: list[list[int]],
    ids: list[int],
    fallback: Plan,
    ranked: bool,
) -> Plan:
    masks = [sum((r[i] == r[j]) << k for k, r in enumerate(proxies)) for i, j in pairs]
    order = choose(masks, len(pairs), 3)[0] if ranked and pairs else list(range(len(pairs)))
    points: list[int] = []
    seen: set[int] = set()
    for j in order:
        i, k = pairs[j]
        if ids[i] != ids[k] and ids[i] not in seen and ids[k] not in seen:
            seen.update((ids[i], ids[k]))
            points.extend((i, k))
        if len(points) == 8:
            break
    count = len(points) // 2
    for i in fallback.points:
        if ids[i] not in seen and len(points) < 8:
            points.append(i)
            seen.add(ids[i])
    return Plan(tuple(points), pairs=count)


def plans(
    clean: list[list[int]], proxies: list[list[int]], meta: dict[str, Any]
) -> dict[str, Plan]:
    ids = meta["ids"]
    end = meta["base"]
    if any(len(r) != len(ids) for r in clean + proxies) or ids[:end] != list(range(end)):
        raise ValueError("Invalid reference dimensions or repeated baseline input")
    fixed, route = _base(clean, proxies, list(range(end)))
    pooled, routed = _base(clean, proxies, list(dict.fromkeys(ids)))
    out = dict(fixed=fixed, route=route, pooled=pooled, routed=routed)
    for kind in ("raw", "bracket", "common"):
        start = end
        end += 2 * len(meta[kind])
        pairs = [(i, i + 1) for i in range(start, end, 2)]
        if kind != "raw":
            for i, j in pairs:
                if clean[0][i] == clean[0][j] or any(
                    r[i] != clean[0][i] or r[j] != clean[0][j] for r in clean
                ):
                    raise ValueError("Reference pairs must agree on opposite labels")
        out[kind] = _select(pairs, proxies, ids, fixed, True)
        if kind == "common":
            out["first"] = _select(pairs, proxies, ids, fixed, False)
    if end != len(ids):
        raise ValueError("Unexpected inputs")
    return {k: out[k] for k in NAMES}


def trace(
    plan: Plan, clean: list[list[int]], row: list[int], change: int = -1
) -> tuple[list[int], list[int], list[int]]:
    points: list[int] = []
    answers: list[int] = []
    distances = [0] * len(clean)
    for _ in range(8):
        j = plan.order(tuple(answers))[len(answers)]
        y = (row[j] + (len(answers) == change)) % 5
        points.append(j)
        answers.append(y)
        distances = [d + (r[j] != y) for d, r in zip(distances, clean, strict=True)]
        if min(distances) > 1:
            break
    return points, answers, distances


def guaranteed(plan: Plan, clean: list[list[int]], row: list[int]) -> bool:
    """For routing errors, replay each prefix. Otherwise one tail edit remains."""
    if plan.router is None:
        return all(sum(r[j] != row[j] for j in plan.points) >= 3 for r in clean)
    prefix = plan.order(())[:2]
    truth = tuple(row[i] for i in prefix)
    for i in range(2):
        for y in range(5):
            if y == truth[i] and i:
                continue
            key = (truth[0], y) if i else (y, truth[1])
            order = plan.order(key)
            required = 3 if key == truth else 2
            for r in clean:
                distance = (key[0] != r[order[0]]) + (key[1] != r[order[1]])
                # Tail corruptions cannot erase a disagreement already in the prefix.
                if distance >= 2:
                    continue
                if distance + sum(row[j] != r[j] for j in order[2:]) < required:
                    return False
    return True


BANK_HASH = "854013eb0ccf024a55665c6118e50ae1ade14c1e339110acffae8cefd0ddcb8f"
LOCK = "6dab4f7542fccfb0279abb08a81a8f30bec3445ac7d4a5822585523e7472813a"
HAND = "285e0ebefbb501342fd8cf431f88591cb253045920a98e97766da1d07d6e35a8"
BANK = Path(__file__).with_name("consensus-v1.json.gz")


@cache
def records(path: Path = BANK) -> list[dict[str, Any]]:
    raw = gzip.decompress(path.read_bytes())
    if sha256(raw).hexdigest() != BANK_HASH:
        raise ValueError("Changed hand study")
    study = json.loads(raw)
    rows: list[dict[str, Any]] = study["rows"]
    keys = [(seed, owner, i) for seed in SEEDS for owner in OWNERS for i in range(8)]
    if (study["protocol"], study["archive"], study["torch"]) != (LOCK, HAND, "2.12.0") or [
        (r["seed"], r["user"], r["first"]) for r in rows
    ] != keys:
        raise ValueError("Incomplete design")
    return rows
