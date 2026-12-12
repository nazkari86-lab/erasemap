"""Constructed and archived comparisons on the same target: the minimum-action class."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from erasemap.ghostgraph import (
    DiscoveryExperiment,
    GraphEdge,
    GraphHypothesis,
    GraphNode,
    predict_trace,
)
from erasemap.ghostgraph_action import action_signature, build_global_policy, run_global_policy
from erasemap.ghostgraph_action_oracle import oracle_global_policy_value
from erasemap.ghostgraph_planner import select_next_experiment
from experiments.run_ghostgraph_v1 import _objects


def constructed() -> tuple[tuple[GraphHypothesis, ...], tuple[DiscoveryExperiment, ...]]:
    nodes = (GraphNode("archive"), GraphNode("database"))
    graphs = tuple(
        GraphHypothesis(
            f"g{i}",
            nodes,
            (GraphEdge(f"e{i}", "archive", "database", f"path-{i}"),),
            ("archive",),
            ("database",),
        )
        for i in range(6)
    )
    probes = tuple(
        DiscoveryExperiment(f"q{i}", tuple(f"path-{j}" for j in subset), ("database",), 1, 1)
        for i, subset in enumerate(
            [(1, 2), (0, 1, 2, 3, 5), (0, 2, 4, 5), (0,), (0, 2), (2, 3, 4, 5)]
        )
    )
    return graphs, probes


def compare(graphs, probes) -> dict[str, Any]:
    certificate = build_global_policy(graphs, probes)
    oracle = oracle_global_policy_value(graphs, probes)
    assert oracle is not None
    assert (certificate.root_worst_case_cost, certificate.root_worst_case_probes) == oracle[:2]
    by_id = {probe.experiment_id: probe for probe in probes}
    results = []
    for truth in graphs:
        expected = action_signature(truth)
        observed, plan_sequence, plan_cost = run_global_policy(certificate, graphs, probes, truth)
        assert observed == expected
        survivors = graphs
        greedy = ()
        while len({action_signature(graph) for graph in survivors}) > 1:
            plan = select_next_experiment(survivors, probes, used_ids=greedy)
            assert plan.selected_experiment_id is not None
            query = by_id[plan.selected_experiment_id]
            trace = predict_trace(truth, query).bits
            survivors = tuple(
                graph for graph in survivors if predict_trace(graph, query).bits == trace
            )
            greedy = (*greedy, query.experiment_id)
        assert {action_signature(graph) for graph in survivors} == {expected}
        results.append(
            {
                "graph": truth.graph_id,
                "global": plan_sequence,
                "global_cost": plan_cost,
                "greedy": greedy,
                "greedy_cost": sum(by_id[q].declared_cost for q in greedy),
            }
        )
    return {
        "hypotheses": len(graphs),
        "probes": len(probes),
        "global_worst_probes": max(len(row["global"]) for row in results),
        "greedy_worst_probes": max(len(row["greedy"]) for row in results),
        "global_worst_cost": max(row["global_cost"] for row in results),
        "greedy_worst_cost": max(row["greedy_cost"] for row in results),
        "all_probes_cost": sum(query.declared_cost for query in probes),
        "without_find_action_classes": len({action_signature(graph) for graph in graphs}),
        "cases": results,
    }


if __name__ == "__main__":
    data = {"constructed": compare(*constructed())}
    archived = json.loads(Path("benchmark/ghostgraph-v1.json").read_text())
    graphs, probes = _objects(archived)[:2]
    data["archived_catalogue"] = compare(graphs, probes)
    print(json.dumps(data, indent=2))
