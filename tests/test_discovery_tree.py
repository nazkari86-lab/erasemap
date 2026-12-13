from __future__ import annotations

import json
from pathlib import Path

import pytest

from erasemap.discovery_tree import DiscoveryPlanningLimit, plan_discovery_tree
from erasemap.ghostgraph import DiscoveryExperiment, GraphEdge, GraphHypothesis, GraphNode
from experiments.run_discovery_tree import run


def test_budget_retains_equivalent_graphs_and_abstains_where_needed() -> None:
    nodes = (GraphNode("backup"), GraphNode("records"))
    cases = (
        ("safe-1", ()),
        ("safe-2", ()),
        ("restore", (GraphEdge("restore", "backup", "records", "restore"),)),
        ("sync", (GraphEdge("sync", "backup", "records", "sync"),)),
    )
    graphs = tuple(
        GraphHypothesis(name, nodes, edges, ("backup",), ("records",))
        for name, edges in cases
    )
    probes = (
        DiscoveryExperiment("paid-restore", ("restore",), ("records",), 1, 2),
        DiscoveryExperiment("zero-sync", ("sync",), ("records",), 1, 0),
    )
    full = plan_discovery_tree(graphs, probes)
    assert full.tree.worst_case_cost == 2 and full.resolved_hypotheses == 4
    budgeted = plan_discovery_tree(graphs, probes, budget=0)
    assert budgeted.resolved_hypotheses == 1 and budgeted.tree.experiment_id == "zero-sync"
    negative = dict(budgeted.tree.branches)[(False,)]
    assert negative.graph_ids == ("restore", "safe-1", "safe-2")
    assert not negative.resolved and not negative.branches
    exact_class = plan_discovery_tree(graphs[0:2], probes, budget=0).tree
    assert exact_class.resolved and exact_class.graph_ids == ("safe-1", "safe-2")
    conditioned = plan_discovery_tree(graphs[:3], probes, used_ids=("zero-sync",))
    assert conditioned.tree.experiment_id == "paid-restore"
    with pytest.raises(DiscoveryPlanningLimit, match="Optimal cost not certified"):
        plan_discovery_tree(graphs, probes, state_limit=1)


def test_discovery_comparison_reproduces_frozen_results() -> None:
    path = Path(__file__).resolve().parents[1] / "benchmark/results/discovery-tree-v1.json"
    assert run() == json.loads(path.read_text(encoding="utf-8"))
