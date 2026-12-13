"""Cost-optimal adaptive trace discovery for a small, deterministic catalogue."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache

from erasemap.ghostgraph import DiscoveryExperiment, GraphHypothesis, relevant_signature
from erasemap.ghostgraph_planner import PlannerCandidate, select_next_experiment

DEFAULT_STATE_LIMIT = 20_000
_Branch = tuple[tuple[bool, ...], int]


class DiscoveryPlanningLimit(ValueError):
    """The planner exhausted its computational budget before certifying an optimum."""


@dataclass(frozen=True, slots=True)
class DiscoveryTree:
    graph_ids: tuple[str, ...]
    worst_case_cost: int
    experiment_id: str | None = None
    branches: tuple[tuple[tuple[bool, ...], DiscoveryTree], ...] = ()
    resolved: bool = True


@dataclass(frozen=True, slots=True)
class DiscoveryPlan:
    tree: DiscoveryTree
    states_evaluated: int
    resolved_hypotheses: int


def _mask_partitions(
    candidates: tuple[PlannerCandidate, ...], graph_ids: tuple[str, ...]
) -> tuple[tuple[int, str, tuple[_Branch, ...]], ...]:
    bits = {graph_id: 1 << index for index, graph_id in enumerate(graph_ids)}
    return tuple(
        (
            candidate.score.declared_cost,
            candidate.experiment_id,
            tuple(
                (branch.trace_bits, sum(bits[graph_id] for graph_id in branch.graph_ids))
                for branch in candidate.partitions
            ),
        )
        for candidate in candidates
        if candidate.separates
    )


def plan_discovery_tree(
    hypotheses: tuple[GraphHypothesis, ...],
    experiments: tuple[DiscoveryExperiment, ...],
    *,
    used_ids: tuple[str, ...] = (),
    state_limit: int = DEFAULT_STATE_LIMIT,
    budget: int | None = None,
    objective: str = "class",
) -> DiscoveryPlan:
    """Plan identification of full trace classes or agreement on return-path existence.

    Hypotheses must already be filtered to observations from used_ids. Predictions must be
    deterministic under isolated experiments. An absent observed branch falls outside the
    represented catalogue and must be handled by the observation layer.

    For "return", a leaf resolves only if all survivors agree on reachability.
    Even unlimited probes may leave opposite answers observationally identical.
    With no budget, resolve as many hypotheses as possible at least worst-case cost.
    With a budget, maximize the number resolved under that per-path spending limit.
    A leaf with unresolved hypotheses calls for abstention.
    """
    if objective not in ("class", "return"):
        raise ValueError("Unknown discovery objective")
    if type(state_limit) is not int or state_limit < 1:
        raise ValueError("state_limit must be a positive integer")
    if budget is not None and (type(budget) is not int or budget < 0):
        raise ValueError("budget must be a non-negative integer or None")
    certificate = select_next_experiment(hypotheses, experiments, used_ids=used_ids)
    graph_ids = certificate.surviving_graph_ids
    partitions = _mask_partitions(certificate.candidates, graph_ids)
    reachable = None
    if objective == "return":
        by_id = {graph.graph_id: graph for graph in hypotheses}
        reachable = sum(
            1 << index for index, name in enumerate(graph_ids)
            if relevant_signature(by_id[name]).edge_paths
        )
    states = 0
    choices: dict[tuple[int, int | None], tuple[int, str, tuple[_Branch, ...]]] = {}

    @cache
    def solve(mask: int, remaining: int | None) -> tuple[int, int]:
        nonlocal states
        if states >= state_limit:
            raise DiscoveryPlanningLimit(f"Optimal cost not certified within {state_limit} states")
        states += 1
        if reachable is not None and (mask & reachable) in (0, mask):
            return mask.bit_count(), 0
        best = (0, 0, "")
        separates = False
        for cost, experiment_id, outcome_masks in partitions:
            branches = tuple(
                (trace, child) for trace, outcome in outcome_masks if (child := mask & outcome)
            )
            if len(branches) < 2:
                continue
            separates = True
            if remaining is not None and cost > remaining:
                continue
            leftover = None if remaining is None else remaining - cost
            scores = tuple(solve(child, leftover) for _, child in branches)
            option = (
                -sum(resolved for resolved, _ in scores),
                cost + max(worst for _, worst in scores),
                experiment_id,
            )
            if option < best:
                best = option
                choices[mask, remaining] = cost, experiment_id, branches
        return (-best[0] if separates or reachable is not None else mask.bit_count()), best[1]

    def build(mask: int, remaining: int | None) -> DiscoveryTree:
        ids = tuple(graph_id for index, graph_id in enumerate(graph_ids) if mask >> index & 1)
        resolved, worst = solve(mask, remaining)
        choice = choices.get((mask, remaining))
        if choice is None:
            return DiscoveryTree(ids, 0, resolved=bool(resolved))
        cost, experiment_id, branches = choice
        leftover = None if remaining is None else remaining - cost
        return DiscoveryTree(
            ids, worst, experiment_id,
            tuple((trace, build(child, leftover)) for trace, child in branches),
            resolved == len(ids),
        )

    root = (1 << len(graph_ids)) - 1
    try:
        resolved, _ = solve(root, budget)
        return DiscoveryPlan(build(root, budget), states, resolved)
    finally:
        solve.cache_clear()
