"""Run the research checks that the local dashboard can demonstrate end-to-end."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from erasemap.ghostgraph import DiscoveryExperiment, GraphEdge, GraphHypothesis, GraphNode
from erasemap.ghostgraph_action import build_global_policy, run_global_policy
from erasemap.recovery_journal import journal_sha256
from erasemap.temporal import (
    RSEProtocol,
    StabilizationControl,
    TemporalTransition,
    TransitionCoverage,
    TransitionObservation,
    evaluate_rse,
)
from erasemap.witness_cut import witness_stabilization_cut
from erasemap.workspace import LocalErasureWorkspace
from erasemap.workspace_demo import seed_demo


def _adaptive_probe_demo() -> dict[str, Any]:
    nodes = (GraphNode("archive"), GraphNode("cache"))
    graphs = tuple(
        GraphHypothesis(
            name,
            nodes,
            (GraphEdge(name, "archive", "cache", name),),
            ("archive",),
            ("cache",),
        )
        for name in ("import", "restore")
    )
    probes = (
        DiscoveryExperiment("check-restore", ("restore",), ("cache",), 1, 1),
        DiscoveryExperiment("check-import", ("import",), ("cache",), 1, 2),
    )
    certificate = build_global_policy(graphs, probes)
    selected, sequence, cost = run_global_policy(certificate, graphs, probes, graphs[1])
    return {
        "possible_paths": len(graphs),
        "probes": sequence,
        "cost": cost,
        "control": selected.minimal_control_sets if selected else (),
    }


def temporal_demo() -> dict[str, Any]:
    transitions = (
        TemporalTransition("restore", frozenset({"archive"}), frozenset({"database"})),
        TemporalTransition("sync", frozenset({"database"}), frozenset({"cache"})),
        TemporalTransition("import", frozenset({"export"}), frozenset({"cache"})),
    )
    observations = tuple(
        TransitionObservation(f"check-{t.id}", t.id, t.id, True) for t in transitions
    )
    coverage = TransitionCoverage(frozenset(t.id for t in transitions), observations)
    protocol = RSEProtocol("registered-paths", frozenset({"cache"}))
    initial = frozenset({"archive", "export"})
    controls = (
        StabilizationControl("block-restore", 2, frozenset({"restore"})),
        StabilizationControl("block-sync", 3, frozenset({"sync"})),
        StabilizationControl("block-import", 2, frozenset({"import"})),
        StabilizationControl("block-both", 5, frozenset({"import", "sync"})),
    )
    baseline = evaluate_rse(initial, transitions, coverage, protocol)
    plan, checks = witness_stabilization_cut(initial, transitions, coverage, protocol, controls)
    bounded, bounded_checks = witness_stabilization_cut(
        initial, transitions, coverage, protocol, controls, max_checks=1
    )
    no_coverage, _ = witness_stabilization_cut(
        initial,
        transitions,
        TransitionCoverage(coverage.required_sensor_ids, observations[:-1]),
        protocol,
        controls,
    )
    return {
        "adaptive": _adaptive_probe_demo(),
        "paths": [["archive", "database", "cache"], ["export", "cache"]],
        "witness": baseline.shortest_witness,
        "baseline": baseline.verdict.value,
        "scope": "registered model",
        "selected": plan.control_ids,
        "controls": [{"id": item.id, "cost": item.cost} for item in controls],
        "minimum_cost": plan.total_cost,
        "checks": checks,
        "result": plan.report.verdict.value,
        "missing_evidence": no_coverage.status.value,
        "limited_checks": bounded_checks,
        "limited_result": bounded.status.value,
    }


def signed_demo(root: Path) -> dict[str, Any]:
    with TemporaryDirectory(prefix="signed-", dir=root) as directory:
        path = Path(directory)
        authority = path / "authority.sqlite"
        backup = path / "archive.sqlite"
        output = path / "recovered.sqlite"
        workspace = LocalErasureWorkspace.initialize(authority)
        seed_demo(workspace)
        workspace.backup(backup)
        plan = workspace.prepare("demo-subject")
        workspace.execute(str(plan["plan_id"]), confirmed_digest=str(plan["plan_digest"]))
        key = Ed25519PrivateKey.generate()
        journal = workspace.export_recovery_journal(key, backup_path=backup)
        checkpoint = journal_sha256(journal)
        authority.unlink()
        result = LocalErasureWorkspace.restore_from_journal(
            backup,
            output,
            raw_journal=journal,
            public_key=key.public_key(),
            expected_sha256=checkpoint,
            require_backup_binding=True,
        )
        recovered = LocalErasureWorkspace(output)
        recovered.replay()
        return {
            "result": result,
            "journal_sha256": checkpoint,
            "removed": recovered.inspect("demo-subject")["counts"],
            "retained": recovered.inspect("demo-retained")["counts"],
            "live_available_during_restore": authority.exists(),
        }
