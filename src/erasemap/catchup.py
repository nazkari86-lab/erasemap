"""Replay only the uncovered suffix of each current shard from one or more old archives."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from itertools import combinations

from erasemap.neural_replay import Ensemble
from erasemap.neural_state import SHARDS, Network, steps
from erasemap.release_journal import Anchor, Journal
from erasemap.resilient_replay import Recovery, decode, recover
from erasemap.stream_archive import Snapshot, Unverified


@dataclass(frozen=True)
class Plan:
    sources: tuple[int, ...]
    start: tuple[int, ...]
    origins: tuple[int | None, ...]
    work: int

    def rank(self) -> tuple[int, int, tuple[int, ...]]:
        return self.work, len(self.sources), tuple(-i for i in self.sources)


class Catchup:
    """Read history from the external publisher. No owner list comes from old files."""

    def __init__(
        self, journal: Journal, anchor: Anchor, sources: Mapping[int, Snapshot]
    ) -> None:
        self.history = journal.read(anchor)
        self.journal = journal
        self.paths = self.history.routes
        self.parts: dict[int, Recovery] = {}
        for turn, snapshot in sources.items():
            if type(turn) is not int or not 0 <= turn < self.history.current.turn:
                raise Unverified("Expected a strictly older release")
            inventory = self.history.inventory(snapshot, turn)
            self.parts[turn] = recover(snapshot.files, inventory, self.paths)
        self.costs = {b: steps(len(rows)) for b, rows in journal.data.parts.items()}
        self.plans = self._plans()

    def _plans(self) -> dict[tuple[int, ...], Plan]:
        turns = sorted(self.parts, reverse=True)
        plans: dict[tuple[int, ...], Plan] = {}
        for size in range(len(turns) + 1):
            for group in combinations(turns, size):
                starts = [0] * SHARDS
                origins: list[int | None] = [None] * SHARDS
                for turn in group:
                    for s, k in self.parts[turn].payloads:
                        if k > starts[s]:
                            starts[s] = k
                            origins[s] = turn
                work = sum(
                    self.costs[block] for s, path in enumerate(self.paths)
                    for block in path[starts[s]:]
                )
                plans[group] = Plan(group, tuple(starts), tuple(origins), work)
        return plans

    def best(self, budget: int) -> Plan:
        if type(budget) is not int or budget < 0:
            raise ValueError("Invalid archive budget")
        return min(
            (p for p in self.plans.values() if len(p.sources) <= budget), key=Plan.rank
        )

    def replay(self, plan: Plan) -> Ensemble:
        if self.plans.get(plan.sources) != plan:
            raise Unverified("Unknown replay plan")
        parts = []
        work = 0
        for shard, path in enumerate(self.paths):
            pos = plan.start[shard]
            version = plan.origins[shard]
            if version is None:
                model = Network.initialize(self.history.seed, shard)
            else:
                model = decode(self.parts[version].payloads[shard, pos])
            for block in path[pos:]:
                model = model.learn(self.journal.data.parts[block])
                work += self.costs[block]
            parts.append(model)
        if work != plan.work:
            raise Unverified("Incorrect replay accounting")
        state = tuple(parts)
        self.journal.read(self.history.anchor).check(state, self.history.current.turn)
        return state

    def diminishing_returns(self) -> bool:
        """Check each elementary square of the subset lattice of archived releases."""
        costs = {frozenset(group): p.work for group, p in self.plans.items()}
        for group, current in costs.items():
            for a, b in combinations(self.parts.keys() - group, 2):
                left, right = costs[group | {a}], costs[group | {b}]
                both = costs[group | {a, b}]
                if (max(left, right) > current or min(left, right) < both
                        or current - left < right - both):
                    return False
        return True
