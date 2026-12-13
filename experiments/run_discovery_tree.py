"""Compare weighted discovery policies on identical, deterministic trace catalogues."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from statistics import mean
from typing import TypedDict

from erasemap.discovery_study import (
    METHODS,
    Matrix,
    baseline_tree,
    catalogues,
    fixture,
    split,
)
from erasemap.discovery_tree import DiscoveryTree, plan_discovery_tree
from erasemap.ghostgraph import (
    DiscoveryExperiment,
    GraphHypothesis,
    predict_trace,
)
from experiments.run_ghostgraph_v1 import _objects

BUDGETS = (1, 3, 5, 10)
ROOT = Path(__file__).resolve().parents[1]


class MethodResult(TypedDict):
    worst_cost: int
    mean_cost: float
    max_probes: int
    total_probes: int
    resolved_within_budget: dict[str, int]


class CatalogueResult(TypedDict):
    graphs: int
    experiments: int
    observable_classes: int
    states_evaluated: int
    oracle_worst_cost: int | None
    oracle_budget_resolved: dict[str, int] | None
    optimal_budget_resolved: dict[str, int]
    methods: dict[str, MethodResult]


def oracle(matrix: Matrix, costs: dict[str, int], rows: tuple[str, ...]) -> int:
    """Exhaust all separating roots recursively, without memoization or tree reuse."""
    candidates = []
    for probe, cost in costs.items():
        groups = split(matrix, rows, probe)
        if len(groups) > 1:
            remaining = {key: price for key, price in costs.items() if key != probe}
            candidates.append(cost + max(oracle(matrix, remaining, group)
                                         for group in groups.values()))
    return min(candidates, default=0)


def _oracle_budget(
    matrix: Matrix, costs: dict[str, int], rows: tuple[str, ...], budget: int
) -> int:
    candidates = []
    for probe, cost in costs.items():
        groups = split(matrix, rows, probe)
        if len(groups) > 1:
            if cost > budget:
                candidates.append(0)
                continue
            remaining = {key: price for key, price in costs.items() if key != probe}
            candidates.append(sum(_oracle_budget(matrix, remaining, group, budget - cost)
                                  for group in groups.values()))
    return max(candidates, default=len(rows))


def _measure(
    tree: DiscoveryTree, matrix: Matrix, costs: dict[str, int]
) -> MethodResult:
    per_graph = {}
    for graph_id, traces in matrix.items():
        node = tree
        spent = probes = 0
        while node.experiment_id is not None:
            probe = node.experiment_id
            node = dict(node.branches)[traces[probe]]
            spent += costs[probe]
            probes += 1
        equivalent = tuple(sorted(key for key, row in matrix.items() if row == traces))
        assert node.graph_ids == equivalent
        per_graph[graph_id] = spent, probes
    worst_cost = max(cost for cost, _ in per_graph.values())
    assert worst_cost == tree.worst_case_cost
    return {
        "worst_cost": worst_cost,
        "mean_cost": mean(cost for cost, _ in per_graph.values()),
        "max_probes": max(probes for _, probes in per_graph.values()),
        "total_probes": sum(probes for _, probes in per_graph.values()),
        "resolved_within_budget": {
            str(budget): sum(cost <= budget for cost, _ in per_graph.values()) for budget in BUDGETS
        },
    }


def _budget_resolved(
    tree: DiscoveryTree, matrix: Matrix, costs: dict[str, int], budget: int
) -> int:
    assert tree.worst_case_cost <= budget
    resolved = 0
    for graph_id, traces in matrix.items():
        node = tree
        used: set[str] = set()
        while node.experiment_id is not None:
            probe = node.experiment_id
            assert probe not in used
            used.add(probe)
            node = dict(node.branches)[traces[probe]]
        assert sum(costs[probe] for probe in used) <= budget
        equivalent = tuple(sorted(key for key, row in matrix.items() if row == traces))
        assert node.resolved == (node.graph_ids == equivalent)
        assert graph_id in node.graph_ids
        resolved += node.resolved
    return resolved


def _compare(
    graphs: tuple[GraphHypothesis, ...],
    experiments: tuple[DiscoveryExperiment, ...],
    *,
    exhaustive: bool,
) -> CatalogueResult:
    matrix = {graph.graph_id: {probe.experiment_id: predict_trace(graph, probe).bits
                             for probe in experiments} for graph in graphs}
    costs = {probe.experiment_id: probe.declared_cost for probe in experiments}
    rows = tuple(sorted(matrix))
    plan = plan_discovery_tree(graphs, experiments)
    reference = oracle(matrix, costs, rows) if exhaustive else None
    if reference is not None:
        assert reference == plan.tree.worst_case_cost
    metrics = {"exact": _measure(plan.tree, matrix, costs)}
    for strategy in METHODS:
        baseline = baseline_tree(strategy, matrix, costs, rows)
        assert plan.tree.worst_case_cost <= baseline.worst_case_cost
        metrics[strategy] = _measure(baseline, matrix, costs)
    optimal_budget, oracle_budget = {}, {}
    for budget in BUDGETS:
        bounded = plan_discovery_tree(graphs, experiments, budget=budget)
        resolved = _budget_resolved(bounded.tree, matrix, costs, budget)
        assert resolved == bounded.resolved_hypotheses
        assert resolved >= max(row["resolved_within_budget"][str(budget)]
                               for row in metrics.values())
        optimal_budget[str(budget)] = resolved
        if exhaustive:
            oracle_budget[str(budget)] = _oracle_budget(matrix, costs, rows, budget)
            assert oracle_budget[str(budget)] == resolved
    return {
        "graphs": len(rows),
        "experiments": len(costs),
        "observable_classes": len({tuple(row.values()) for row in matrix.values()}),
        "states_evaluated": plan.states_evaluated,
        "oracle_worst_cost": reference,
        "oracle_budget_resolved": oracle_budget if exhaustive else None,
        "optimal_budget_resolved": optimal_budget,
        "methods": metrics,
    }


def run() -> dict[str, object]:
    class CaseResult(CatalogueResult):
        family: str
        seed: int

    cases: list[CaseResult] = []
    better: Counter[str] = Counter()
    totals: Counter[str] = Counter()
    budgets: Counter[tuple[str, str]] = Counter()
    bounded: Counter[str] = Counter()
    for family, seed, size in catalogues():
        graphs, experiments = fixture(family, seed, size)
        result = _compare(graphs, experiments, exhaustive=size == 6)
        bounded.update(result["optimal_budget_resolved"])
        cases.append({"family": family, "seed": seed, **result})
        methods = result["methods"]
        for name, values in methods.items():
            totals[name] += values["worst_cost"]
            for budget, count in values["resolved_within_budget"].items():
                budgets[name, budget] += count
            if values["worst_cost"] > methods["exact"]["worst_cost"]:
                better[name] += 1
    legacy = json.loads((ROOT / "benchmark/ghostgraph-v1.json").read_text(encoding="utf-8"))
    legacy_graphs, legacy_experiments = _objects(legacy)
    return {
        "scope": "project_authored_deterministic_catalogues_in_scope",
        "case_count": len(cases),
        "oracle_case_count": sum(case["oracle_worst_cost"] is not None for case in cases),
        "truth_graph_count": sum(case["graphs"] for case in cases),
        "worst_cost_totals": {name: totals[name] for name in ("exact", *METHODS)},
        "strict_improvement_cases": {name: better[name] for name in METHODS},
        "resolved_within_budget": {
            name: {str(budget): budgets[name, str(budget)] for budget in BUDGETS}
            for name in ("exact", *METHODS)
        },
        "optimal_budget_resolved": dict(bounded),
        "legacy_catalogue": _compare(legacy_graphs, legacy_experiments, exhaustive=True),
        "cases": cases,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--output", type=Path, help="write a new report")
    action.add_argument("--check", type=Path, help="reproduce and compare a saved report")
    args = parser.parse_args()
    result = run()
    if args.check:
        expected = json.loads(args.check.read_text(encoding="utf-8"))
        if expected != result:
            raise SystemExit("Discovery comparison differs from the saved report.")
        print(f"Matched {result['case_count']} cases, {result['oracle_case_count']} exhaustive")
    else:
        args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
