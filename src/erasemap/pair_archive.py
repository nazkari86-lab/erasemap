"""Optimal row reads for a broken ring of pairwise totals. No per-owner files."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import lru_cache
from itertools import combinations, permutations
from typing import TypeAlias

from erasemap.ridge_state import Statistics

Ring: TypeAlias = tuple[int, ...]
Edge: TypeAlias = tuple[int, int]
Terms: TypeAlias = tuple[tuple[int, int], ...]
N = 8
DELETIONS = tuple(g for k in range(1, 4) for g in combinations(range(N), k))


def edges(order: Ring) -> tuple[Edge, ...]:
    if len(order) != N or set(order) != set(range(N)) or any(type(x) is not int for x in order):
        raise ValueError("Invalid archive order")
    return tuple(zip(order, order[1:] + order[:1], strict=True))


def _paths(order: Ring, missing: frozenset[int], lost: int) -> list[Ring]:
    # Cut immediately after a removed vertex, so the last path never wraps.
    start = next(i for i, x in enumerate(order) if x in missing)
    result = []
    current: list[int] = []
    for j in range(1, N + 1):
        i = (start + j) % N
        if order[i] in missing or (i - 1) % N == lost:
            if current:
                result.append(tuple(current))
            current = []
        if order[i] not in missing:
            current.append(order[i])
    return result


@dataclass(frozen=True)
class Plan:
    order: Ring
    excluded: tuple[int, ...]
    lost: int
    files: Terms
    raw: Terms
    cost: int

    def check(self, counts: Ring) -> None:
        _validate(self.order, self.excluded, self.lost, counts)
        archive = edges(self.order)
        balance = [0] * N
        for group in (self.files, self.raw):
            if len({i for i, _ in group}) != len(group):
                raise ValueError("Repeated read")
            if any(
                type(i) is not int
                or i not in range(N)
                or type(c) is not int
                or abs(c) not in (1, 2)
                for i, c in group
            ):
                raise ValueError("Invalid coefficient")
        for slot, coefficient in self.files:
            if slot == self.lost:
                raise ValueError("Unavailable summary")
            for person in archive[slot]:
                if person in self.excluded:
                    raise ValueError("Forbidden archive")
                balance[person] += coefficient
        for person, coefficient in self.raw:
            if person in self.excluded:
                raise ValueError("Forbidden record")
            balance[person] += coefficient
        if balance != [int(i not in self.excluded) for i in range(N)]:
            raise ValueError("Incomplete reconstruction")
        if sum(counts[i] for i, _ in self.raw) != self.cost:
            raise ValueError("Invalid cost")


def _validate(order: Ring, excluded: Ring, lost: int, counts: Ring) -> None:
    edges(order)
    if (
        type(lost) is not int
        or not -1 <= lost < N
        or not 1 <= len(excluded) < N
        or len(set(excluded)) != len(excluded)
        or any(type(i) is not int or i not in order for i in excluded)
        or len(counts) != N
        or any(type(v) is not int or v <= 0 for v in counts)
    ):
        raise ValueError("Invalid deletion, loss or counts")


def plan(order: Ring, excluded: Ring, lost: int, counts: Ring, *, positive: bool = False) -> Plan:
    _validate(order, excluded, lost, counts)
    files = []
    raw = []
    for path in _paths(order, frozenset(excluded), lost):
        chosen = -1
        if len(path) % 2:
            # Null vector + - + - ... +. The cheapest owner can be subtracted.
            chosen = min(
                range(0, len(path), 2 if positive else 1),
                key=lambda j: (counts[path[j]], j % 2, path[j]),
            )
            raw.append((path[chosen], (-1 if chosen % 2 else 1)))
        incoming = 0
        for j, person in enumerate(path):
            rhs = 1 - ((-1 if j % 2 else 1) if j == chosen else 0)
            outgoing = rhs - incoming
            if outgoing:
                files.append((order.index(person), outgoing))
            incoming = outgoing
        if incoming:
            raise ValueError("Path not closed")
    result = Plan(order, excluded, lost, tuple(files), tuple(raw), sum(counts[i] for i, _ in raw))
    result.check(counts)
    return result


def restore(
    p: Plan, counts: Ring, pair: Callable[[int], Statistics], raw: Callable[[int], Statistics]
) -> Statistics:
    """Callbacks must authenticate the inventory, contents and feature definition."""
    p.check(counts)
    links = edges(p.order)
    total: list[list[int]] = []
    for terms, read, is_pair in ((p.files, pair, True), (p.raw, raw, False)):
        for i, c in terms:
            block = read(i)
            expected = sum(counts[j] for j in links[i]) if is_pair else counts[i]
            if block.count != expected:
                raise ValueError("Wrong population")
            if not total:
                total = [[0] * len(row) for row in block.values]
            for dest, row in zip(total, block.values, strict=True):
                if len(dest) != len(row):
                    raise ValueError("Summary dimensions changed")
                for j, v in enumerate(row):
                    dest[j] += c * v
    return Statistics(tuple(tuple(row) for row in total))


def _chain_cost(values: Ring) -> int:
    return min(values) if len(values) % 2 else 0


@lru_cache(maxsize=4096)
def _costs(values: Ring) -> tuple[int, int]:
    base = _chain_cost(values)
    worst = max(
        [base] + [_chain_cost(values[:i]) + _chain_cost(values[i:]) for i in range(1, len(values))]
    )
    return base, worst - base


@lru_cache(maxsize=1)
def _schedules() -> tuple[tuple[Ring, ...], ...]:
    return tuple(tuple(_paths(tuple(range(N)), frozenset(g), -1)) for g in DELETIONS)


def rank(order: Ring, counts: Ring) -> tuple[int, int, Ring]:
    _validate(order, (0,), -1, counts)
    nominal = worst = 0
    for scenario in _schedules():
        cost = increase = 0
        for positions in scenario:
            value, delta = _costs(tuple(counts[order[j]] for j in positions))
            cost += value
            increase = max(increase, delta)
        nominal += cost
        worst += cost + increase
    return worst, nominal, order


def rankings(counts: Ring) -> Iterable[tuple[int, int, Ring]]:
    for tail in permutations(range(1, N)):
        if tail[0] < tail[-1]:
            yield rank((0, *tail), counts)


@lru_cache(maxsize=16)
def placement(counts: Ring) -> Ring:
    return min(rankings(counts))[2]
