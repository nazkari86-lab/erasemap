"""Exact stabilization by branching only on controls that block a concrete witness."""

from __future__ import annotations

from heapq import heappop, heappush
from typing import TypeAlias

from erasemap.temporal import (
    ReachableStateLimitError,
    RSEProtocol,
    RSEVerdict,
    StabilizationControl,
    StabilizationPlan,
    StabilizationStatus,
    TemporalTransition,
    TransitionCoverage,
    evaluate_rse,
)

PlanKey: TypeAlias = tuple[int, int, tuple[str, ...]]
_WITNESS_CACHE_LIMIT = 64


def witness_stabilization_cut(
    initial: frozenset[str],
    transitions: tuple[TemporalTransition, ...],
    coverage: TransitionCoverage,
    protocol: RSEProtocol,
    controls: tuple[StabilizationControl, ...],
    *,
    max_checks: int = 65_536,
    reuse_witnesses: bool = True,
) -> tuple[StabilizationPlan, int]:
    """Return a minimum verified plan and the number of distinct guard sets replayed."""
    if max_checks < 1:
        raise ValueError("max_checks must be positive")
    transition_ids = {transition.id for transition in transitions}
    by_id = {control.id: control for control in controls}
    if len(by_id) != len(controls):
        raise ValueError("duplicate stabilization control id")
    if any(control.guarded_transition_ids - transition_ids for control in controls):
        raise ValueError("control guards an unknown transition")
    permitted = tuple(control for control in controls if control.permitted)

    empty: frozenset[str] = frozenset()
    try:
        baseline = evaluate_rse(initial, transitions, coverage, protocol)
    except ReachableStateLimitError as exc:
        return StabilizationPlan((), 0, StabilizationStatus.UNVERIFIED, exc.report), 1
    if baseline.verdict is RSEVerdict.RSE_VERIFIED:
        return StabilizationPlan((), 0, StabilizationStatus.OPTIMAL, baseline), 1
    if not baseline.coverage.complete:
        return StabilizationPlan((), 0, StabilizationStatus.UNVERIFIED, baseline), 1
    if baseline.verdict is RSEVerdict.SNAPSHOT_INCOMPLETE:
        return StabilizationPlan((), 0, StabilizationStatus.INFEASIBLE, baseline), 1

    # The first verified entry removed from the heap also minimizes control count and IDs.
    queue: list[tuple[PlanKey, int, frozenset[str]]] = [((0, 0, ()), 0, empty)]
    best: dict[frozenset[str], PlanKey] = {empty: (0, 0, ())}
    witnesses: dict[frozenset[str], None] = {}
    checks = 1
    sequence = 0
    while queue:
        key, _, guards = heappop(queue)
        if best[guards] != key:
            continue
        cost, count, ids = key
        # Disabling other transitions cannot invalidate a concrete executable path.
        witness = next((path for path in witnesses if guards.isdisjoint(path)), None)
        if witness is None:
            if guards and checks == max_checks:
                return StabilizationPlan((), 0, StabilizationStatus.UNVERIFIED, baseline), checks
            try:
                report = (
                    evaluate_rse(
                        initial, transitions, coverage, protocol, guarded_transition_ids=guards
                    )
                    if guards
                    else baseline
                )
            except ReachableStateLimitError as exc:
                # An unexamined lower-cost entry prevents claiming an optimum.
                return StabilizationPlan(
                    (), 0, StabilizationStatus.UNVERIFIED, exc.report
                ), checks + 1
            checks += bool(guards)
            if report.verdict is RSEVerdict.RSE_VERIFIED:
                return StabilizationPlan(ids, cost, StabilizationStatus.OPTIMAL, report), checks
            witness = frozenset(report.shortest_witness or ())
            if reuse_witnesses and witness not in witnesses:
                if len(witnesses) == _WITNESS_CACHE_LIMIT:
                    del witnesses[next(iter(witnesses))]
                witnesses[witness] = None
        for control in permitted:
            if not control.guarded_transition_ids & witness:
                continue
            more_guards = guards | control.guarded_transition_ids
            next_ids = tuple(sorted((*ids, control.id)))
            next_key = (cost + control.cost, count + 1, next_ids)
            if more_guards not in best or next_key < best[more_guards]:
                best[more_guards] = next_key
                sequence += 1
                heappush(queue, (next_key, sequence, more_guards))

    return StabilizationPlan((), 0, StabilizationStatus.INFEASIBLE, baseline), checks
