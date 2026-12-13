"""Compare policies that can see and spend the remaining budget at each branch."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from erasemap.discovery_study import METHODS, Matrix, baseline_tree, catalogues, fixture
from erasemap.discovery_tree import DiscoveryTree, plan_discovery_tree
from erasemap.ghostgraph import (
    DiscoveryExperiment,
    GraphHypothesis,
    predict_trace,
    relevant_signature,
)

MAX_BUDGET = 30


@dataclass
class _Counts:
    present: int = 0
    absent: int = 0
    unique: int = 0
    equivalent: int = 0
    unresolved: int = 0
    ambiguous_return: int = 0

    @property
    def resolved(self) -> int:
        return self.unique + self.equivalent + self.present + self.absent

    def record(self, category: str, ambiguous_return: bool) -> None:
        self.ambiguous_return += ambiguous_return
        if category == "present":
            self.present += 1
        elif category == "absent":
            self.absent += 1
        elif category == "unique":
            self.unique += 1
        elif category == "equivalent":
            self.equivalent += 1
        else:
            self.unresolved += 1


def _paths(graph: GraphHypothesis) -> list[list[str]]:
    edges = {edge.edge_id: edge for edge in graph.edges}
    return [
        [edges[path[0]].source_id, *(edges[edge].target_id for edge in path)]
        for path in relevant_signature(graph).edge_paths
    ]


def _replay(
    tree: DiscoveryTree,
    matrix: Matrix,
    probes: dict[str, DiscoveryExperiment],
    graph_id: str,
    budget: int,
    reachable: frozenset[str] | None,
) -> tuple[str, list[dict[str, Any]], tuple[str, ...]]:
    """Derive the verdict from all predicted traces, including unaffordable probes."""
    traces = matrix[graph_id]
    candidates = tuple(sorted(matrix))
    node = tree
    steps = []
    while node.experiment_id is not None:
        probe = probes[node.experiment_id]
        budget -= probe.declared_cost
        observed = traces[probe.experiment_id]
        following = tuple(g for g in candidates if matrix[g][probe.experiment_id] == observed)
        node = dict(node.branches)[observed]
        if budget < 0 or len(following) >= len(candidates) or node.graph_ids != following:
            raise ValueError("Invalid diagnostic branch or budget")
        steps.append({
            "probe": probe.experiment_id,
            "cost": probe.declared_cost,
            "remaining": budget,
            "before": len(candidates),
            "after": len(following),
            "operations": probe.enabled_operation_ids,
            "checkpoints": probe.checkpoint_node_ids,
            "time_buckets": probe.time_buckets,
            "trace": observed,
        })
        candidates = following
    complete = all(matrix[g] == traces for g in candidates)
    if reachable is not None:
        complete = len(reachable.intersection(candidates)) in (0, len(candidates))
    if node.resolved != complete or node.graph_ids != candidates:
        raise ValueError("Final candidates do not match the discovery objective")
    category = "unresolved"
    if complete and reachable is not None:
        category = "present" if graph_id in reachable else "absent"
    elif complete:
        category = "unique" if len(candidates) == 1 else "equivalent"
    return category, steps, candidates


def compare_discovery(
    budget: int, family: str = "all", objective: str = "class"
) -> dict[str, Any]:
    if objective not in ("class", "return"):
        raise ValueError("Invalid discovery objective")
    if type(budget) is not int or not 0 <= budget <= MAX_BUDGET:
        raise ValueError("Invalid discovery budget")
    totals = {name: _Counts() for name in ("optimal", *METHODS)}
    examples: dict[str, dict[str, Any]] = {}
    cases: list[dict[str, Any]] = []
    for name, seed, size in catalogues(family):
        graphs, experiments = fixture(name, seed, size)
        probes = {probe.experiment_id: probe for probe in experiments}
        routes = {graph.graph_id: _paths(graph) for graph in graphs}
        costs = {key: probe.declared_cost for key, probe in probes.items()}
        matrix = {
            graph.graph_id: {key: predict_trace(graph, probe).bits for key, probe in probes.items()}
            for graph in graphs
        }
        rows = tuple(sorted(matrix))
        reachable = frozenset(g for g in rows if routes[g]) if objective == "return" else None
        # This ceiling uses all observations and is never passed to the policies.
        inseparable = {
            g for g in rows
            if any(matrix[g] == matrix[h] and bool(routes[g]) != bool(routes[h]) for h in rows)
        }
        exact = plan_discovery_tree(graphs, experiments, budget=budget, objective=objective)
        plans = {"optimal": exact.tree}
        for strategy in METHODS:
            plans[strategy] = baseline_tree(strategy, matrix, costs, rows, budget, reachable)
        outcomes = {}
        for method, tree in plans.items():
            counts = _Counts()
            for graph_id in rows:
                category, steps, survivors = _replay(
                    tree, matrix, probes, graph_id, budget, reachable
                )
                ambiguous = graph_id in inseparable and category in ("equivalent", "unresolved")
                if objective == "class" and category == "unresolved":
                    ambiguous = False
                counts.record(category, ambiguous)
                totals[method].record(category, ambiguous)
                example = "ambiguous" if ambiguous else category
                if method == "optimal" and (
                    example not in examples or len(steps) > len(examples[example]["steps"])
                ):
                    examples[example] = {
                        "family": name,
                        "seed": seed,
                        "graph": graph_id,
                        "size": size,
                        "steps": steps,
                        "survivors": survivors,
                        "paths": {g: routes[g] for g in survivors},
                    }
            if counts.resolved > exact.resolved_hypotheses:
                raise ValueError("A baseline exceeded the computed optimum")
            if method == "optimal" and counts.resolved != exact.resolved_hypotheses:
                raise ValueError("Discovery plan coverage differs from replay")
            outcomes[method] = asdict(counts)
        cases.append({"family": name, "seed": seed, "size": size, "outcomes": outcomes})
    return {
        "schema": "erasemap.discovery-comparison.v2",
        "scope": "synthetic_equal_weight_deterministic_graphs",
        "family": family,
        "objective": objective,
        "budget": budget,
        "catalogues": len(cases),
        "hypotheses": sum(case["size"] for case in cases),
        "totals": {method: asdict(counts) for method, counts in totals.items()},
        "examples": examples,
        "cases": cases,
    }
