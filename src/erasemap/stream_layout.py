"""Online prefix placement for a uniform next deletion, with and without targeted loss."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from itertools import accumulate

from erasemap.checkpoint_placement import Key, Layout, Profile
from erasemap.stream_data import Block, Routes

POLICIES = ("fixed", "nominal", "robust", "fixed_xor", "planned_xor")
LIMIT = 8


@dataclass(frozen=True)
class Selection:
    saved: int = 0
    fault_saved: int = 0
    layout: Layout = ()

    def rank(self, robust: bool) -> tuple[int, int, Layout]:
        return (-self.fault_saved if robust else 0, -self.saved, self.layout)


def _put(
    plans: dict[int, Selection], count: int, plan: Selection, robust: bool
) -> None:
    if count not in plans or plan.rank(robust) < plans[count].rank(robust):
        plans[count] = plan


@lru_cache(maxsize=4096)
def _local(
    p: Profile, shard: int, allowed: tuple[int, ...], robust: bool
) -> dict[int, Selection]:
    # Each transition closes the owner interval [b,c). Usable prefixes are b and a.
    best = {0: Selection()}
    paths = {(0, b): Selection(layout=((shard, b),)) for b in allowed}
    for size in range(1, min(LIMIT, len(allowed)) + 1):
        future: dict[tuple[int, int], Selection] = {}
        for (a, b), part in paths.items():
            for c in (*allowed, p.end):
                if c <= b:
                    continue
                plan = Selection(
                    part.saved + p.benefit(b, c),
                    part.fault_saved + p.work[a] * (p.first[c] - p.first[b]),
                    part.layout if c == p.end else (*part.layout, (shard, c)),
                )
                if c == p.end:
                    _put(best, size, plan, robust)
                elif (b, c) not in future or plan.rank(robust) < future[b, c].rank(robust):
                    future[b, c] = plan
        paths = future
    return best


def select(
    routes: Routes,
    costs: Mapping[Block, int],
    candidates: set[Key],
    robust: bool,
) -> dict[int, Selection]:
    """Optimize every attainable budget up to LIMIT over available states only."""
    if not routes or not candidates <= {
        (s, i) for s, path in enumerate(routes) for i in range(1, len(path))
    }:
        raise ValueError("Invalid layout candidates")
    plans = {0: Selection()}
    for s, path in enumerate(routes):
        if not path:
            continue
        # First appearances are the only boundaries that can invalidate a prefix.
        first = tuple(int(k[1] == 1) for k in path)
        if any(k[1] not in (1, 2) or (k[0], 1) not in path[:i+1] for i, k in enumerate(path)):
            raise ValueError("First session must precede any later session")
        profile = Profile(
            tuple(accumulate((costs[b] for b in path), initial=0)),
            tuple(accumulate(first, initial=0)),
            0,
        )
        choices = _local(profile, s, tuple(sorted(i for j, i in candidates if j == s)), robust)
        merged: dict[int, Selection] = {}
        for i, left in plans.items():
            for j, right in choices.items():
                if i + j <= LIMIT:
                    _put(merged, i + j, Selection(
                        left.saved + right.saved, left.fault_saved + right.fault_saved,
                        left.layout + right.layout,
                    ), robust)
        plans = merged
    return plans


def place(
    routes: Routes, costs: Mapping[Block, int], available: set[Key], policy: str
) -> Layout:
    if policy not in POLICIES:
        raise ValueError("Unknown placement policy")
    interior = {(s, k) for s, k in available if 0 < k < len(routes[s])}
    budget = min(len(interior), LIMIT - int(policy.endswith("_xor")))
    if policy in ("fixed", "fixed_xor"):
        return tuple(sorted(x for x in interior if x[1] in (2, 4)))[:budget]
    return select(routes, costs, interior, policy == "robust")[budget].layout
