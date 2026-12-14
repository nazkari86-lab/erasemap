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
    exhaustive: bool = False,
    matching: bool = False,
    protect: bool = False,
) -> tuple[Choice, ...]:
    """Pareto points or all tilings. Slot i connects order[i] and order[i+1]."""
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
    if exhaustive and n > 8:
        raise ValueError("Too many owners for enumeration")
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
                and (not protect or (v not in blocked and seq[j - 2] not in blocked))
            ):
                tile = Choice(seq[j - 2 : j + 1], ((mid, -1),), (left, i), counts[mid])
                options.extend(p.append(tile) for p in dp[j - 2])
        dp.append(tuple(options) if exhaustive else _prune(options))
    return dp[-1]


def select(options: tuple[Choice, ...], cap: int) -> Choice | None:
    """Minimize rows, then exposure, then file count under a hard exposure cap."""
    return min(
        (c for c in options if len(c.exposed) <= cap),
        key=lambda c: (c.cost, *c.point),
        default=None,
    )


def check(
    choice: Choice,
    order: Ring,
    counts: Ring,
    drop: Ring,
    lost: Ring,
    blocked: Ring,
    protect: bool,
    cap: int,
) -> None:
    """Independently account for the observable span before any payload read."""
    n = len(order)
    total = [0] * n
    adj: list[set[int]] = [set() for _ in order]
    direct: set[int] = set()
    if len(set(choice.files)) != len(choice.files):
        raise ValueError("Repeated slot")
    for i in choice.files:
        if type(i) is not int or i not in range(n) or i in lost:
            raise ValueError("Missing pair")
        a, b = order[i], order[(i + 1) % n]
        if a in drop or b in drop:
            raise ValueError("Forbidden pair")
        adj[a].add(b)
        adj[b].add(a)
        total[a] += 1
        total[b] += 1
    for i, factor in choice.raw:
        if (
            type(i) is not int
            or i not in range(n)
            or i in drop
            or i in blocked
            or i in direct
            or type(factor) is not int
            or factor not in (-1, 1)
        ):
            raise ValueError("Forbidden raw read")
        total[i] += factor
        direct.add(i)
    if total != [int(i not in drop) for i in range(n)]:
        raise ValueError("Wrong coverage")
    if sum(counts[i] for i in direct) != choice.cost:
        raise ValueError("Wrong row count")
    visible = direct.copy()
    todo = list(direct)
    while todo:
        fresh = adj[todo.pop()] - visible
        todo.extend(fresh)
        visible.update(fresh)
    if (
        len(visible) > cap
        or sorted(visible) != sorted(choice.exposed)
        or (protect and not visible.isdisjoint(blocked))
    ):
        raise ValueError("Exposure exceeds agreement")
