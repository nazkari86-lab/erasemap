from __future__ import annotations

from dataclasses import replace

import pytest

from erasemap.cdc import evaluate_actions
from erasemap.ghostgraph import (
    DiscoveryEvidence,
    DiscoveryReport,
    DiscoveryVerdict,
    GraphEdge,
    GraphHypothesis,
    GraphNode,
    relevant_signature,
)
from erasemap.pcug_domain import PCUGVerdict, SolverStatus
from erasemap.temporal import StabilizationControl
from erasemap.unified import EraSeMapStage, EraSeMapVerdict, StageStatus, run_erasemap
from tests.pcug_factories import complete_action_set


def _hidden_graph() -> GraphHypothesis:
    return GraphHypothesis(
        graph_id="backup-restore",
        nodes=(GraphNode("backup"), GraphNode("database")),
        edges=(GraphEdge("restore", "backup", "database", "restore"),),
        initial_node_ids=("backup",),
        residual_node_ids=("database",),
    )


def _discovery(
    graph: GraphHypothesis,
    verdict: DiscoveryVerdict = DiscoveryVerdict.GRAPH_DISCOVERED,
) -> DiscoveryReport:
    return DiscoveryReport(
        verdict=verdict,
        surviving_graph_ids=(graph.graph_id,),
        path_signatures=(relevant_signature(graph),),
        evidence=DiscoveryEvidence.complete(),
        inconsistency=None,
    )


def test_one_pipeline_composes_all_mandatory_stages() -> None:
    case = complete_action_set()
    hidden = _hidden_graph()
    disabled_action = replace(case.actions[0], id="disabled-erase", permitted=False)

    result = run_erasemap(
        case.graph,
        replace(case.protocol, max_exact_actions=len(case.actions)),
        (*case.actions, disabled_action),
        _discovery(hidden),
        {hidden.graph_id: hidden},
    )

    assert result.verdict is EraSeMapVerdict.COMPLETE_WITHIN_ENVELOPE
    assert result.certificate_ready
    assert tuple(item.stage for item in result.stages) == tuple(EraSeMapStage)
    assert result.stages[-1].status is StageStatus.COMPLETE
    assert result.deletion_plan.complete
    assert result.stabilization_plan is not None
    assert result.stabilization_plan.complete


@pytest.mark.parametrize("baseline_complete", [False, True])
def test_exact_action_limit_leaves_erase_and_prove_unverified(baseline_complete: bool) -> None:
    case = complete_action_set()
    hidden = _hidden_graph()
    graph = (
        evaluate_actions(case.graph, case.protocol, case.actions).graph
        if baseline_complete
        else case.graph
    )
    protocol = replace(case.protocol, max_exact_actions=1)

    result = run_erasemap(
        graph, protocol, case.actions, _discovery(hidden), {hidden.graph_id: hidden}
    )

    assert result.verdict is EraSeMapVerdict.UNVERIFIED
    assert not result.certificate_ready
    assert [(stage.stage, stage.status) for stage in result.stages] == [
        (EraSeMapStage.FIND, StageStatus.COMPLETE),
        (EraSeMapStage.ERASE, StageStatus.UNVERIFIED),
        (EraSeMapStage.PROVE, StageStatus.UNVERIFIED),
    ]
    assert "3 permitted actions" in result.stages[1].explanation
    assert "limit of 1" in result.stages[1].explanation
    assert "recovery replay was skipped" in result.stages[2].explanation
    assert result.topology_envelope is not None
    assert result.stabilization_plan is None
    assert result.deletion_plan.verdict is PCUGVerdict.UNVERIFIED
    assert result.deletion_plan.solver_status is SolverStatus.UNVERIFIED
    assert result.deletion_plan.action_ids == ()
    assert result.deletion_plan.total_cost == 0
    assert result.deletion_plan.lower_cost_bound == 0
    assert result.deletion_plan.upper_cost_bound is None
    assert result.deletion_plan.report == evaluate_actions(graph, protocol, ())
    assert (result.deletion_plan.report.verdict is PCUGVerdict.COMPLETE) == baseline_complete


def test_invalid_cdc_action_still_raises_validation_error() -> None:
    case = complete_action_set()
    hidden = _hidden_graph()
    action = case.actions[0]
    invalid_action = replace(
        action, transitions=(replace(action.transitions[0], target_id="unregistered"),)
    )

    with pytest.raises(ValueError, match="targets unknown node"):
        run_erasemap(
            case.graph,
            case.protocol,
            (invalid_action,),
            _discovery(hidden),
            {hidden.graph_id: hidden},
        )


def test_action_limit_keeps_cdc_graph_validation() -> None:
    case = complete_action_set()
    hidden = _hidden_graph()
    protocol = replace(
        case.protocol, max_exact_actions=1, source_ids=frozenset({"unregistered"})
    )

    with pytest.raises(ValueError, match="unknown source id"):
        run_erasemap(
            case.graph, protocol, case.actions, _discovery(hidden), {hidden.graph_id: hidden}
        )


def test_unverified_discovery_blocks_temporal_certificate() -> None:
    case = complete_action_set()
    hidden = _hidden_graph()

    result = run_erasemap(
        case.graph,
        case.protocol,
        case.actions,
        _discovery(hidden, DiscoveryVerdict.NO_OBSERVED_RECURRENCE),
        {hidden.graph_id: hidden},
    )

    assert result.verdict is EraSeMapVerdict.UNVERIFIED
    assert not result.certificate_ready
    assert result.topology_envelope is None
    assert result.stabilization_plan is None
    assert result.stages[-1].status is StageStatus.UNVERIFIED


def test_infeasible_temporal_control_prevents_complete() -> None:
    case = complete_action_set()
    hidden = _hidden_graph()
    forbidden = (
        StabilizationControl("guard:restore", 1, frozenset({"restore"}), permitted=False),
    )

    result = run_erasemap(
        case.graph,
        case.protocol,
        case.actions,
        _discovery(hidden),
        {hidden.graph_id: hidden},
        temporal_controls=forbidden,
    )

    assert result.verdict is EraSeMapVerdict.INCOMPLETE
    assert not result.certificate_ready
    assert result.stages[-1].status is StageStatus.INCOMPLETE


def test_invalid_temporal_controls_fail_closed() -> None:
    case = complete_action_set()
    hidden = _hidden_graph()
    duplicate_controls = (
        StabilizationControl("duplicate", 1, frozenset({"restore"})),
        StabilizationControl("duplicate", 2, frozenset({"restore"})),
    )

    result = run_erasemap(
        case.graph,
        case.protocol,
        case.actions,
        _discovery(hidden),
        {hidden.graph_id: hidden},
        temporal_controls=duplicate_controls,
    )

    assert result.verdict is EraSeMapVerdict.UNVERIFIED
    assert result.stabilization_plan is None
    assert result.stages[-1].status is StageStatus.UNVERIFIED


def test_invalid_discovery_evidence_fails_closed() -> None:
    case = complete_action_set()
    hidden = _hidden_graph()
    discovery = replace(
        _discovery(hidden),
        evidence=replace(DiscoveryEvidence.complete(), observations_complete=False),
    )

    result = run_erasemap(
        case.graph,
        case.protocol,
        case.actions,
        discovery,
        {hidden.graph_id: hidden},
    )

    assert result.verdict is EraSeMapVerdict.UNVERIFIED
    assert result.stages[0].status is StageStatus.UNVERIFIED


def test_stale_discovery_hypothesis_fails_closed() -> None:
    case = complete_action_set()
    hidden = _hidden_graph()
    stale = replace(_discovery(hidden), surviving_graph_ids=("removed-from-catalogue",))

    result = run_erasemap(
        case.graph,
        case.protocol,
        case.actions,
        stale,
        {hidden.graph_id: hidden},
    )

    assert result.verdict is EraSeMapVerdict.UNVERIFIED
    assert result.topology_envelope is None
    assert result.stabilization_plan is None
    assert result.stages[0].status is StageStatus.UNVERIFIED
