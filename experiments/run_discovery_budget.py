"""Replay the budget-aware policies and cross-check small path tasks exhaustively."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

from erasemap.discovery_comparison import compare_discovery
from erasemap.discovery_study import Matrix, catalogues, fixture
from erasemap.discovery_tree import plan_discovery_tree
from erasemap.ghostgraph import GraphHypothesis, predict_trace, relevant_signature

BUDGETS = (0, 3, 5, 10, 30)


def _reachable(graph: GraphHypothesis) -> bool:
    seen = set(graph.initial_node_ids)
    todo = list(seen)
    while todo:
        node = todo.pop()
        if node in graph.residual_node_ids:
            return True
        for edge in graph.edges:
            if edge.source_id == node and edge.target_id not in seen:
                seen.add(edge.target_id)
                todo.append(edge.target_id)
    return False


def _oracle(
    matrix: Matrix,
    truth: dict[str, bool],
    rows: tuple[str, ...],
    costs: dict[str, int],
    budget: int,
) -> int:
    if len({truth[row] for row in rows}) == 1:
        return len(rows)
    best = 0
    for name, cost in costs.items():
        if cost > budget:
            continue
        groups: dict[tuple[bool, ...], list[str]] = {}
        for row in rows:
            groups.setdefault(matrix[row][name], []).append(row)
        if len(groups) > 1:
            best = max(
                best,
                sum(
                    _oracle(matrix, truth, tuple(group), costs, budget - cost)
                    for group in groups.values()
                ),
            )
    return best


def verify_paths() -> dict[str, int]:
    checked = exhaustive = 0
    for family, seed, size in catalogues():
        graphs, experiments = fixture(family, seed, size)
        truth = {graph.graph_id: _reachable(graph) for graph in graphs}
        for graph in graphs:
            if truth[graph.graph_id] != bool(relevant_signature(graph).edge_paths):
                raise ValueError(f"Reachability mismatch at {seed}/{graph.graph_id}")
            checked += 1
        if size != 6:
            continue
        costs = {probe.experiment_id: probe.declared_cost for probe in experiments}
        matrix = {
            g.graph_id: {q.experiment_id: predict_trace(g, q).bits for q in experiments}
            for g in graphs
        }
        for budget in BUDGETS:
            count = _oracle(matrix, truth, tuple(truth), costs, budget)
            plan = plan_discovery_tree(graphs, experiments, objective="return", budget=budget)
            if count != plan.resolved_hypotheses:
                raise ValueError(f"Oracle mismatch at {seed}, budget {budget}")
            exhaustive += 1
    return {"graphs": checked, "exhaustive_path_catalogue_budgets": exhaustive}


def run() -> dict[str, Any]:
    checks = verify_paths()
    rows = []
    for objective in ("class", "return"):
        for budget in BUDGETS:
            report = compare_discovery(budget, objective=objective)
            raw = json.dumps(report.pop("cases"), sort_keys=True, separators=(",", ":"))
            report.pop("examples")
            rows.append({**report, "case_sha256": hashlib.sha256(raw.encode()).hexdigest()})
    return {"checks": checks, "rows": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--output", type=Path)
    action.add_argument("--check", type=Path)
    args = parser.parse_args()
    result = run()
    if args.check:
        if result != json.loads(args.check.read_text(encoding="utf-8")):
            raise SystemExit("Discovery budget study differs from the saved results.")
        print("Matched all budget-aware results.", result["checks"])
    else:
        args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
