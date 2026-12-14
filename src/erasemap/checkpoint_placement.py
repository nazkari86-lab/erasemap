"""Choose fixed-size intermediate checkpoints for a single fallback anywhere in training.

Each independent series has an always available initial state and a final serving
state. The adversary removes one intermediate checkpoint across the workload.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from itertools import accumulate
from typing import TypeAlias

Key: TypeAlias = tuple[int, int]
Layout: TypeAlias = tuple[Key, ...]
Requests: TypeAlias = Iterable[tuple[int, ...]]


@dataclass(frozen=True)
class Profile:
    work: tuple[int, ...]
    first: tuple[int, ...]
    constant: int

    def __post_init__(self) -> None:
        if (
            len(self.work) < 2
            or len(self.work) != len(self.first)
            or self.work[0]
            or self.first[0]
            or any(type(x) is not int or x < 0 for x in (*self.work, *self.first, self.constant))
            or any(b <= a for a, b in zip(self.work, self.work[1:], strict=False))
            or any(b < a for a, b in zip(self.first, self.first[1:], strict=False))
        ):
            raise ValueError("Invalid checkpoint profile")

    @property
    def end(self) -> int:
        return len(self.work) - 1

    def loss(self, previous: int, current: int, following: int) -> int:
        return (self.work[current] - self.work[previous]) * (
            self.first[following] - self.first[current]
        )

    def benefit(self, current: int, following: int) -> int:
        return self.work[current] * (self.first[following] - self.first[current])


def profiles(
    groups: tuple[tuple[int, ...], ...], cost: dict[int, int], requests: Requests
) -> tuple[Profile, ...]:
    people = [p for g in groups for p in g]
    if (
        not groups
        or any(not g for g in groups)
        or len(set(people)) != len(people)
        or set(people) != cost.keys()
        or any(type(v) is not int or v < 1 for v in cost.values())
    ):
        raise ValueError("Invalid partition")
    counts = [[0] * len(g) for g in groups]
    constants = [0] * len(groups)
    total = 0
    for removal in requests:
        selected = set(removal)
        if (
            not selected
            or len(selected) != len(removal)
            or not selected <= cost.keys()
            or any(type(p) is not int for p in removal)
        ):
            raise ValueError("Invalid deletion set")
        total += 1
        for i, group in enumerate(groups):
            first = next((k for k, p in enumerate(group) if p in selected), None)
            if first is None:
                continue
            counts[i][first] += 1
            constants[i] += sum(cost[p] for p in group if p not in selected)
    if not total:
        raise ValueError("Empty workload")
    return tuple(
        Profile(
            tuple(accumulate((cost[p] for p in g), initial=0)),
            tuple(accumulate(counts[i], initial=0)),
            constants[i],
        )
        for i, g in enumerate(groups)
    )


@dataclass(frozen=True)
class Plan:
    layout: Layout
    nominal: int
    extra: int
    worst_key: Key | None

    @property
    def worst(self) -> int:
        return self.nominal + self.extra


def evaluate(data: tuple[Profile, ...], layout: Layout) -> Plan:
    if tuple(sorted(set(layout))) != layout or any(
        not (0 <= s < len(data) and 0 < k < data[s].end) for s, k in layout
    ):
        raise ValueError("Invalid layout")
    cost = sum(p.constant for p in data)
    largest = 0
    lost = None
    for i, p in enumerate(data):
        chain = [0, *(k for s, k in layout if s == i), p.end]
        for j in range(1, len(chain) - 1):
            a, b, c = chain[j - 1 : j + 2]
            cost -= p.benefit(b, c)
            extra = p.loss(a, b, c)
            if extra > largest:
                largest = extra
                lost = (i, b)
    return Plan(layout, cost, largest, lost)


Choice: TypeAlias = tuple[int, Layout]


def _per_shard(p: Profile, shard: int, cap: int) -> dict[int, Choice]:
    # A transition a,b -> b,c finalizes the interval served by b. Minimize negative
    # saved work, so equal costs are resolved lexicographically on the retained keys.
    best: dict[int, Choice] = {0: (0, ())}
    active: dict[tuple[int, int], Choice] = {(0, b): (0, ()) for b in range(1, p.end)}
    used = 0
    while active:
        used += 1
        upcoming: dict[tuple[int, int], Choice] = {}
        for (a, b), (value, keys) in active.items():
            for c in range(b + 1, p.end + 1):
                if p.loss(a, b, c) > cap:
                    break
                option = (value - p.benefit(b, c), (*keys, (shard, b)))
                if c == p.end:
                    best[used] = min(option, best.get(used, option))
                else:
                    upcoming[b, c] = min(option, upcoming.get((b, c), option))
        active = upcoming
    return best


def optimize(data: tuple[Profile, ...], *, robust: bool) -> dict[int, Plan]:
    """Return the optimum for each exact storage budget, with deterministic ties."""
    if not data:
        raise ValueError("Empty placement problem")
    losses = {0} | {
        p.loss(a, b, c)
        for p in data
        for a in range(p.end)
        for b in range(a + 1, p.end)
        for c in range(b + 1, p.end + 1)
    }
    solutions: dict[int, Plan] = {}
    for cap in sorted(losses) if robust else [max(losses)]:
        options: dict[int, Choice] = {0: (0, ())}
        for shard, p in enumerate(data):
            partial = _per_shard(p, shard, cap)
            combined: dict[int, Choice] = {}
            for i, (x, left) in options.items():
                for j, (y, right) in partial.items():
                    merged = (x + y, left + right)
                    combined[i + j] = min(merged, combined.get(i + j, merged))
            options = combined
        for budget, (_, layout) in options.items():
            plan = evaluate(data, layout)

            def rank(v: Plan) -> tuple[int, int, Layout]:
                return (v.worst if robust else v.nominal, v.nominal, v.layout)

            if budget not in solutions or rank(plan) < rank(solutions[budget]):
                solutions[budget] = plan
    return solutions
