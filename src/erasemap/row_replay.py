"""Exact replay for joint row-local updates. Metadata is separate from the checkpoint payload."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TypeVar

Event = tuple[int, ...]
Events = tuple[Event, ...]
Version = tuple[int, int]
Cache = frozenset[Version]
T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class Plan:
    replay: tuple[int, ...]
    inputs: dict[int, tuple[Version, ...]]
    final: dict[int, Version]
    reads: Cache
    affected: tuple[int, ...]


def layout(events: Events, stride: int) -> Cache:
    """Include the final state of each row. Zero means no intermediate checkpoints."""
    if type(stride) is not int or stride < 0:
        raise ValueError("Expected a nonnegative stride")
    last: dict[int, int] = {}
    counts: dict[int, int] = {}
    keep = set()
    for i, event in enumerate(events):
        for row in event:
            last[row] = i
            counts[row] = counts.get(row, 0) + 1
            if stride and counts[row] % stride == 0:
                keep.add((i, row))
    return frozenset(keep | {(i, r) for r, i in last.items()})


def plan(events: Events, removed: frozenset[int], cached: Cache) -> Plan:
    """Find the least replay set under opaque joint operations and unbounded scratch space.

    IDs in cached refer to row values just after an event. Resolve an unchanged row
    to its actual writer. Never fetch a value of a row after an invalidating event.
    """
    if any(type(i) is not int or not 0 <= i < len(events) for i in removed):
        raise ValueError("Unknown removal")
    requests: dict[int, list[int]] = {}
    for i, row in cached:
        if type(i) is not int or not 0 <= i < len(events) or type(row) is not int or row < 0:
            raise ValueError("Bad row cache")
        requests.setdefault(i, []).append(row)
    parents: dict[int, tuple[Version, ...]] = {}
    last: dict[int, Version] = {}
    dirty: set[int] = set()
    saved: dict[Version, Version] = {}
    affected = []
    for i, rows in enumerate(events):
        if len(set(rows)) != len(rows) or any(type(r) is not int or r < 0 for r in rows):
            raise ValueError("Bad event")
        if i in removed:
            dirty.update(rows)
            for r in rows:
                last.setdefault(r, (-1, r))
        else:
            parents[i] = tuple(last.get(r, (-1, r)) for r in rows)
            if not dirty.isdisjoint(rows):
                dirty.update(rows)
                affected.append(i)
            for r in rows:
                last[r] = i, r
        for r in requests.get(i, ()):
            if r in last and r not in dirty:
                saved[last[r]] = i, r

    needed = list(last.values())
    replay: set[int] = set()
    uses: dict[Version, Version] = {}
    while needed:
        key = needed.pop()
        producer = key[0]
        if producer < 0 or producer in replay:
            continue
        if key in saved:
            uses[key] = saved[key]
        else:
            replay.add(producer)
            needed.extend(parents[producer])
    # A required event may also supply one of its other outputs for free.
    reads = frozenset(k for v, k in uses.items() if v[0] not in replay)
    return Plan(tuple(i for i in parents if i in replay), parents, last, reads, tuple(affected))


def execute(
    events: Events,
    spec: Plan,
    initial: Callable[[int], T],
    update: Callable[[int, tuple[T, ...]], tuple[T, ...]],
    read: Callable[[Version], T],
) -> dict[int, T]:
    """Run a trusted plan. State values are immutable. Reads and training are lazy."""
    state: dict[Version, T] = {}
    positions: dict[int, list[int]] = {}
    for i, row in spec.reads:
        positions.setdefault(i, []).append(row)
    if positions:
        writers: dict[int, int] = {}
        for i, rows in enumerate(events):
            for r in rows:
                writers[r] = i
            for r in positions.get(i, ()):
                state[writers[r], r] = read((i, r))

    def fetch(key: Version) -> T:
        if key[0] == -1 and key not in state:
            state[key] = initial(key[1])
        return state[key]

    for i in spec.replay:
        values = update(i, tuple(fetch(v) for v in spec.inputs[i]))
        for r, value in zip(events[i], values, strict=True):
            state[i, r] = value
    return {r: fetch(v) for r, v in spec.final.items()}


@dataclass(frozen=True)
class RowIndex:
    """Compiled for full writer checkpoints only, one edge to the next access per row."""

    predecessor: tuple[tuple[Version, ...], ...]
    following: tuple[tuple[int, ...], ...]
    last: dict[int, int]

    @classmethod
    def compile(cls, events: Events) -> RowIndex:
        last: dict[int, int] = {}
        predecessor = []
        successors: list[set[int]] = [set() for _ in events]
        for i, rows in enumerate(events):
            if len(set(rows)) != len(rows) or any(type(r) is not int or r < 0 for r in rows):
                raise ValueError("Bad event")
            predecessor.append(tuple((last.get(r, -1), r) for r in rows))
            for r in rows:
                if r in last:
                    successors[last[r]].add(i)
                last[r] = i
        return cls(
            tuple(predecessor), tuple(tuple(sorted(children)) for children in successors), last
        )

    def select(self, removed: frozenset[int]) -> tuple[dict[int, int], tuple[int, ...]]:
        if any(type(i) is not int or not 0 <= i < len(self.following) for i in removed):
            raise ValueError("Unknown removal")
        reached = set(removed)
        pending = list(removed)
        while pending:
            for child in self.following[pending.pop()]:
                if child not in reached:
                    reached.add(child)
                    pending.append(child)
        start = self.last.copy()
        for i in reached:
            for prior, row in self.predecessor[i]:
                if prior not in reached:
                    start[row] = prior
        return start, tuple(sorted(reached.difference(removed)))
