"""Exact single-reader tradeoffs on a ring broken into paths.

Every Pareto plan tiles paths by singletons, pairs and signed triples.
The proof and the scope of 'exposed' are in docs/READER_RU.md.
"""

from __future__ import annotations

from dataclasses import dataclass

from erasemap.pair_archive import Ring, Terms

Point = tuple[int, int, int]


@dataclass(frozen=True, order=True)
class Choice:
    exposed: Ring = ()
    raw: Terms = ()
    files: Ring = ()
    cost: int = 0

    @property
    def point(self) -> Point:
        return len(self.exposed), self.cost, len(self.files)

    def append(self, tile: Choice) -> Choice:
        return Choice(
            self.exposed + tile.exposed,
            self.raw + tile.raw,
            self.files + tile.files,
            self.cost + tile.cost,
        )


def _prune(options: list[Choice]) -> tuple[Choice, ...]:
    kept: list[Choice] = []
    seen: dict[int, int] = {}
    for c in sorted(options, key=lambda x: (x.point, x)):
        _, cost, files = c.point
        if any(f <= files and price <= cost for f, price in seen.items()):
            continue
        seen[files] = cost
        kept.append(c)
    return tuple(kept)


def frontier(
    order: Ring,
    counts: Ring,
    drop: Ring,
    lost: Ring = (),
    blocked: Ring = (),
    *,
    matching: bool = False,
) -> tuple[Choice, ...]:
    """All undominated points. Slot i connects order[i] and order[i+1]."""
    n = len(order)
    if (
        not 3 <= n <= 256
        or len(counts) != n
        or any(type(v) is not int or v <= 0 for v in counts)
        or any(
            type(i) is not int or i not in range(n) for a in (order, drop, lost, blocked) for i in a
        )
        or any(len(set(a)) != len(a) for a in (order, drop, lost, blocked))
        or not 0 < len(drop) < n
        or not set(drop).isdisjoint(blocked)
    ):
        raise ValueError("Bad order or availability")
    # Rotate beyond one exclusion. A tile never crosses a cut.
    start = order.index(drop[0]) + 1
    seq = order[start:] + order[:start]
    dp: list[tuple[Choice, ...]] = [(Choice(),)]
    for j, v in enumerate(seq):
        if v in drop:
            dp.append(dp[-1])
            continue
        options: list[Choice] = []
        if v not in blocked:
            tile = Choice((v,), ((v, 1),), (), counts[v])
            options.extend(p.append(tile) for p in dp[j])
        i = (start + j - 1) % n
        if j and i not in lost and seq[j - 1] not in drop:
            tile = Choice(files=(i,))
            options.extend(p.append(tile) for p in dp[j - 1])
            left, mid = (i - 1) % n, seq[j - 1]
            if (
                not matching
                and j >= 2
                and mid not in blocked
                and left not in lost
                and seq[j - 2] not in drop
            ):
                tile = Choice(seq[j - 2 : j + 1], ((mid, -1),), (left, i), counts[mid])
                options.extend(p.append(tile) for p in dp[j - 2])
        dp.append(_prune(options))
    return dp[-1]


def select(options: tuple[Choice, ...], cap: int) -> Choice | None:
    """Minimize rows, then exposure, then file count under a hard exposure cap."""
    return min(
        (c for c in options if len(c.exposed) <= cap),
        key=lambda c: (c.cost, *c.point),
        default=None,
    )
