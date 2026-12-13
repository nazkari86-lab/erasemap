"""Synthetic catalogues and adaptive policies shared by the study and the dashboard."""

from __future__ import annotations

import random
from collections.abc import Iterator
from fractions import Fraction
from itertools import combinations
from typing import Literal

from erasemap.discovery_tree import DiscoveryTree
from erasemap.ghostgraph import (
    DiscoveryExperiment,
    GraphEdge,
    GraphHypothesis,
    GraphNode,
)

Strat = Literal["minimax", "greedy", "pairs_per_cost"]
Trace = tuple[bool, ...]
Matrix = dict[str, dict[str, Trace]]
FAMILIES = {
    "archive": (
        "archive", "records", (
            ("archive", "sql"), ("sql", "records"), ("archive", "records"),
            ("archive", "export"), ("export", "records"), ("sql", "export"),
        ),
    ),
    "sync": (
        "source", "records", (
            ("source", "replica"), ("replica", "records"), ("source", "mirror"),
            ("mirror", "records"), ("replica", "mirror"), ("mirror", "replica"),
        ),
    ),
    "reindex": (
        "export", "vector", (
            ("export", "worker"), ("worker", "embedding"), ("embedding", "vector"),
            ("worker", "vector"), ("export", "embedding"), ("export", "vector"),
        ),
    ),
    "retry": (
        "queue", "records", (
            ("queue", "worker"), ("worker", "retry"), ("retry", "worker"),
            ("worker", "records"), ("retry", "records"), ("queue", "retry"),
        ),
    ),
}
METHODS: tuple[Strat, ...] = ("minimax", "greedy", "pairs_per_cost")


def catalogues(family: str = "all") -> Iterator[tuple[str, int, int]]:
    """Keep the original seeds and graph counts even when filtering by family."""
    if family != "all" and family not in FAMILIES:
        raise ValueError("Unknown recovery family")
    for index, name in enumerate(FAMILIES):
        if family in {"all", name}:
            for number in range(64):
                yield name, 2026121400 + index * 100 + number, 6 if number < 16 else 20


def fixture(
    family: str, seed: int, count: int
) -> tuple[tuple[GraphHypothesis, ...], tuple[DiscoveryExperiment, ...]]:
    rng = random.Random(seed)
    start, target, links = FAMILIES[family]
    node_ids = sorted({name for edge in links for name in edge})
    checkpoints = [name for name in node_ids if name != start]
    nodes = tuple(GraphNode(name) for name in node_ids)
    steps = dict(zip("abcdef", links, strict=True))
    edges = tuple(GraphEdge(op, *ends, op) for op, ends in sorted(steps.items()))
    signatures = rng.sample(range(2 ** len(edges)), count)
    graphs = tuple(
        GraphHypothesis(
            f"g{serial:02d}", nodes,
            tuple(edge for bit, edge in enumerate(edges) if mask >> bit & 1),
            (start,), (target,),
        )
        for serial, mask in enumerate(signatures)
    )
    operation_sets = [*combinations(steps, 1), *combinations(steps, 2), tuple(steps)]
    selected = rng.sample(operation_sets[:-1], rng.randrange(5, 12))
    selected.append(tuple(steps))
    experiments = tuple(
        DiscoveryExperiment(
            f"q{serial:02d}", ops,
            tuple(sorted(rng.sample(checkpoints, rng.randrange(1, len(checkpoints) + 1)))),
            rng.randrange(1, 4), rng.randrange(1, 8) + len(ops) - 1,
        )
        for serial, ops in enumerate(selected)
    )
    return graphs, experiments


def split(matrix: Matrix, rows: tuple[str, ...], probe: str) -> dict[Trace, tuple[str, ...]]:
    groups: dict[Trace, list[str]] = {}
    for row in rows:
        groups.setdefault(matrix[row][probe], []).append(row)
    return {trace: tuple(group) for trace, group in groups.items()}


def baseline_tree(
    strategy: Strat,
    matrix: Matrix,
    costs: dict[str, int],
    rows: tuple[str, ...],
    budget: int | None = None,
    reachable: frozenset[str] | None = None,
) -> DiscoveryTree:
    def opposite_pairs(group: tuple[str, ...]) -> int:
        assert reachable is not None
        positive = len(reachable.intersection(group))
        return positive * (len(group) - positive)

    if reachable is not None and opposite_pairs(rows) == 0:
        return DiscoveryTree(rows, 0)
    ranked: list[tuple[tuple[Fraction | int | str, ...], str, dict[Trace, tuple[str, ...]]]] = []
    for probe, cost in costs.items():
        if budget is not None and cost > budget:
            continue
        groups = split(matrix, rows, probe)
        if len(groups) <= 1:
            continue
        sizes = tuple(len(group) for group in groups.values())
        if reachable is None:
            largest = max(sizes)
            residual = sum(n * n for n in sizes)
            separated = len(rows) ** 2 - residual
        else:
            pairs = [opposite_pairs(group) for group in groups.values()]
            largest = max(pairs)
            residual = sum(pairs)
            separated = opposite_pairs(rows) - residual
        rank: tuple[Fraction | int | str, ...]
        if strategy == "minimax":
            rank = (largest, residual, cost, probe)
        elif strategy == "greedy":
            rank = (residual, cost, probe)
        else:
            rank = (-Fraction(separated, cost), residual, cost, probe)
        ranked.append((rank, probe, groups))
    if not ranked:
        equivalent = reachable is None and all(matrix[g] == matrix[rows[0]] for g in rows)
        return DiscoveryTree(rows, 0, resolved=equivalent)
    _, probe, groups = min(ranked)
    remaining = None if budget is None else budget - costs[probe]
    branches = tuple(
        (trace, baseline_tree(strategy, matrix, costs, group, remaining, reachable))
        for trace, group in groups.items()
    )
    return DiscoveryTree(
        rows,
        costs[probe] + max(child.worst_case_cost for _, child in branches),
        probe,
        branches,
        all(child.resolved for _, child in branches),
    )
