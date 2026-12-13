from __future__ import annotations

import json
from pathlib import Path

import pytest

from erasemap.discovery_comparison import compare_discovery
from erasemap.discovery_study import METHODS, Matrix, baseline_tree
from erasemap.discovery_tree import plan_discovery_tree
from erasemap.ghostgraph import DiscoveryExperiment, GraphEdge, GraphHypothesis, GraphNode
from experiments.run_discovery_budget import run


def test_reachability_and_observational_equivalence_are_different() -> None:
    nodes = (GraphNode("backup"), GraphNode("index"))
    first, second = (GraphEdge(op, "backup", "index", op) for op in ("a", "b"))
    graphs = tuple(
        GraphHypothesis(name, nodes, edges, ("backup",), ("index",))
        for name, edges in (("g1", (first,)), ("g2", (second,)), ("g3", ()))
    )
    probes = (DiscoveryExperiment("test", ("a",), ("index",), 1, 1),)
    assert plan_discovery_tree(graphs, probes).resolved_hypotheses == 3
    result = plan_discovery_tree(graphs, probes, objective="return")
    assert result.resolved_hypotheses == 1
    assert not dict(result.tree.branches)[(False,)].resolved
    enough = plan_discovery_tree(graphs[:2], probes, budget=0, objective="return")
    assert enough.resolved_hypotheses == 2 and enough.tree.experiment_id is None
    assert plan_discovery_tree(graphs[1:], probes, objective="return").resolved_hypotheses == 0
    with pytest.raises(ValueError, match="objective"):
        plan_discovery_tree(graphs, probes, objective="other")


def test_baselines_take_the_affordable_branch() -> None:
    matrix: Matrix = {str(n): {"split": (n < 2,), "cheap": (n == 0,)} for n in range(4)}
    for method in METHODS:
        plan = baseline_tree(method, matrix, {"split": 9, "cheap": 2}, tuple(matrix), 2)
        assert plan.experiment_id == "cheap" and plan.worst_case_cost == 2
        assert dict(plan.branches)[(True,)].resolved
        assert not dict(plan.branches)[(False,)].resolved


def test_dashboard_filters_and_examples() -> None:
    for invalid in (-1, 31, True):
        with pytest.raises(ValueError):
            compare_discovery(invalid)
    with pytest.raises(ValueError):
        compare_discovery(1, family="unknown")
    with pytest.raises(ValueError):
        compare_discovery(1, objective="unknown")
    result = compare_discovery(10, family="sync", objective="return")
    assert result["catalogues"] == 64 and result["hypotheses"] == 1056
    assert {row["family"] for row in result["cases"]} == {"sync"}
    mixed = result["examples"]["ambiguous"]
    assert set(map(bool, mixed["paths"].values())) == {True, False}
    for item in result["examples"].values():
        assert sum(s["cost"] for s in item["steps"]) <= 10


def test_v2_reproduces_replay_hashes_counts_and_path_oracle() -> None:
    path = Path(__file__).resolve().parents[1] / "benchmark/results/discovery-budget-v2.json"
    assert run() == json.loads(path.read_text(encoding="utf-8"))
