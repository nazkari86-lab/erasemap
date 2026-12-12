from __future__ import annotations

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier
from typing import cast

import pytest

from erasemap.workspace import LocalErasureWorkspace, WorkspaceError

_EMPTY = {"records": 0, "projection": 0, "managed_snapshot": 0}
_ONE_COPY_EACH = {"records": 1, "projection": 1, "managed_snapshot": 1}


def _plan_fields(plan: dict[str, object]) -> tuple[str, str]:
    return cast(str, plan["plan_id"]), cast(str, plan["plan_digest"])


def test_executes_only_after_exact_local_approval_and_durably_erases_one_subject(
    tmp_path: Path,
) -> None:
    path = tmp_path / "workspace ? #.sqlite"
    workspace = LocalErasureWorkspace.initialize(path)
    workspace.put("target", "shared-record", "private café marker")
    workspace.put("retain", "shared-record", "retained payload")
    assert workspace.snapshot() == 2

    pending = workspace.prepare("target")
    plan_id, digest = _plan_fields(pending)
    assert pending["state"] == "pending"
    assert pending["counts"] == _ONE_COPY_EACH
    assert workspace.verify(plan_id)["verdict"] == "UNVERIFIED"
    with pytest.raises(WorkspaceError, match="requires approval"):
        workspace.execute(plan_id)
    with pytest.raises(WorkspaceError, match="digest does not match"):
        workspace.approve(plan_id, "sha256:" + "0" * 64)

    owner = LocalErasureWorkspace(path)
    assert owner.plan(plan_id) == pending
    approved = owner.approve(plan_id, digest)
    assert approved == owner.approve(plan_id, digest)
    assert approved["state"] == "approved"
    assert workspace.verify(plan_id)["verdict"] == "UNVERIFIED"
    executed = workspace.execute(plan_id)
    assert executed["state"] == "executed"
    assert executed["counts"] == _EMPTY
    assert executed["erased_counts"] == _ONE_COPY_EACH

    restarted = LocalErasureWorkspace(path)
    assert restarted.execute(plan_id) == executed
    assert restarted.replay() == 1
    proof = restarted.verify(plan_id)
    assert proof["verdict"] == "COMPLETE_WITHIN_ENVELOPE"
    assert proof["counts"] == _EMPTY
    assert proof["tombstone_present"] is True
    assert proof["tombstone_matches_plan"] is True
    assert proof["replay_eligible"] == 0
    assert str(proof["proof_digest"]).startswith("sha256:")
    assert restarted.inspect("retain")["counts"] == _ONE_COPY_EACH
    assert "private café marker" not in json.dumps(
        [pending, approved, executed, proof],
        ensure_ascii=False,
    )
    with pytest.raises(WorkspaceError, match="tombstone"):
        restarted.put("target", "new-record", "private payload returning")
    with closing(sqlite3.connect(path)) as db:
        for table in _ONE_COPY_EACH:
            assert db.execute(f"SELECT subject_id, payload FROM {table}").fetchall() == [
                ("retain", "retained payload")
            ]


def test_stale_data_with_same_counts_blocks_approval_and_execution(tmp_path: Path) -> None:
    workspace = LocalErasureWorkspace.initialize(tmp_path / "workspace.sqlite")
    workspace.put("target", "r1", "old")
    plan_id, digest = _plan_fields(workspace.prepare("target"))
    workspace.put("target", "r1", "changed")
    with pytest.raises(WorkspaceError, match="data changed"):
        workspace.approve(plan_id, digest)

    fresh_id, fresh_digest = _plan_fields(workspace.prepare("target"))
    workspace.approve(fresh_id, fresh_digest)
    workspace.put("target", "r1", "latest")
    with pytest.raises(WorkspaceError, match="data changed"):
        workspace.execute(fresh_id)
    assert workspace.verify(fresh_id)["verdict"] == "UNVERIFIED"
    assert workspace.inspect("target")["counts"] == {
        "records": 1,
        "projection": 1,
        "managed_snapshot": 0,
    }


def test_missing_subject_cannot_gain_a_tombstone(tmp_path: Path) -> None:
    workspace = LocalErasureWorkspace.initialize(tmp_path / "workspace.sqlite")
    assert workspace.inspect("unknown")["counts"] == _EMPTY
    with pytest.raises(WorkspaceError, match="No registered records"):
        workspace.prepare("unknown")
    workspace.put("unknown", "r1", "first payload")
    assert workspace.inspect("unknown")["tombstone_present"] is False


def test_approved_and_pending_plans_expire_across_restart(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 1_700_000_000
    monkeypatch.setattr("erasemap.workspace.time.time", lambda: now)
    path = tmp_path / "workspace.sqlite"
    workspace = LocalErasureWorkspace.initialize(path)
    workspace.put("target", "r1", "test payload")
    pending = workspace.prepare("target")
    pending_id, pending_digest = _plan_fields(pending)
    approved_id, approved_digest = _plan_fields(workspace.prepare("target"))
    workspace.approve(approved_id, approved_digest)

    now = cast(int, pending["expires_at"])
    restarted = LocalErasureWorkspace(path)
    assert restarted.plan(pending_id)["expired"] is True
    with pytest.raises(WorkspaceError, match="approval window"):
        restarted.approve(pending_id, pending_digest)
    with pytest.raises(WorkspaceError, match="approval window"):
        restarted.execute(approved_id)
    assert restarted.verify(approved_id)["verdict"] == "UNVERIFIED"


def test_stale_snapshot_replay_is_blocked_and_fresh_proof_notices_residue(tmp_path: Path) -> None:
    path = tmp_path / "workspace.sqlite"
    workspace = LocalErasureWorkspace.initialize(path)
    workspace.put("target", "r1", "stale target payload")
    workspace.put("retain", "r1", "retained payload")
    workspace.snapshot()
    plan_id, digest = _plan_fields(workspace.prepare("target"))
    workspace.approve(plan_id, digest)
    workspace.execute(plan_id)
    verified = workspace.verify(plan_id)
    assert verified["verdict"] == "COMPLETE_WITHIN_ENVELOPE"

    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "INSERT INTO managed_snapshot VALUES (?, ?, ?, ?)",
            ("target", "r1", "stale target payload", "old-revision"),
        )
        db.execute("DELETE FROM records WHERE subject_id = 'retain'")
        db.execute("DELETE FROM projection WHERE subject_id = 'retain'")

    restarted = LocalErasureWorkspace(path)
    assert restarted.replay() == 1
    assert restarted.inspect("retain")["counts"] == _ONE_COPY_EACH
    incomplete = restarted.verify(plan_id)
    assert incomplete["verdict"] == "INCOMPLETE"
    assert incomplete["counts"] == {"records": 0, "projection": 0, "managed_snapshot": 1}
    assert incomplete["replay_eligible"] == 0
    assert incomplete["proof_digest"] != verified["proof_digest"]

    assert restarted.snapshot() == 1
    assert restarted.verify(plan_id)["verdict"] == "COMPLETE_WITHIN_ENVELOPE"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("DELETE FROM tombstones WHERE plan_id = ?", (plan_id,))
    assert restarted.verify(plan_id)["verdict"] == "INCOMPLETE"


def test_replay_preserves_newer_live_payload(tmp_path: Path) -> None:
    path = tmp_path / "workspace.sqlite"
    workspace = LocalErasureWorkspace.initialize(path)
    workspace.put("subject", "r1", "old value")
    workspace.snapshot()
    workspace.put("subject", "r1", "new value")
    assert workspace.replay() == 1
    assert workspace.replay() == 1
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT payload FROM records").fetchall() == [("new value",)]
        assert db.execute("SELECT payload FROM projection").fetchall() == [("new value",)]


def test_parallel_executions_of_competing_approved_plans(tmp_path: Path) -> None:
    path = tmp_path / "workspace.sqlite"
    workspace = LocalErasureWorkspace.initialize(path)
    workspace.put("target", "r1", "test payload")
    plans = [_plan_fields(workspace.prepare("target")) for _ in range(2)]
    for plan_id, digest in plans:
        workspace.approve(plan_id, digest)
    barrier = Barrier(2, timeout=5)

    def execute(plan_id: str) -> dict[str, object] | str:
        worker = LocalErasureWorkspace(path)
        barrier.wait()
        try:
            return worker.execute(plan_id)
        except WorkspaceError as exc:
            return str(exc)

    with ThreadPoolExecutor(max_workers=2) as pool:
        left, right = pool.map(execute, (plan_id for plan_id, _ in plans))

    winners = [item for item in (left, right) if isinstance(item, dict)]
    assert len(winners) == 1
    for (plan_id, _), result in zip(plans, (left, right), strict=True):
        if isinstance(result, str):
            assert "tombstone" in result
            assert workspace.verify(plan_id)["verdict"] == "UNVERIFIED"
        else:
            assert workspace.verify(plan_id)["verdict"] == "COMPLETE_WITHIN_ENVELOPE"


def test_workspace_refuses_foreign_files_and_detects_changed_schema_and_identity(
    tmp_path: Path,
) -> None:
    path = tmp_path / "workspace.sqlite"
    with pytest.raises(WorkspaceError, match="existing regular file"):
        LocalErasureWorkspace(path)
    assert not path.exists()

    workspace = LocalErasureWorkspace.initialize(path)
    workspace.put("target", "r1", "data")
    with pytest.raises(WorkspaceError, match="new file"):
        LocalErasureWorkspace.initialize(path)
    assert workspace.inspect("target")["counts"] != _EMPTY

    symlink = tmp_path / "symlink.sqlite"
    symlink.symlink_to(path)
    for unsafe in (symlink, tmp_path):
        with pytest.raises(WorkspaceError, match="existing regular file"):
            LocalErasureWorkspace(unsafe)

    foreign = tmp_path / "foreign.sqlite"
    with closing(sqlite3.connect(foreign)) as db, db:
        db.execute("CREATE TABLE records (data TEXT NOT NULL)")
    with pytest.raises(WorkspaceError, match="not a recognized"):
        LocalErasureWorkspace(foreign)

    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE workspace_identity SET token = ?", ("f" * 32,))
    with pytest.raises(WorkspaceError, match="identity has changed"):
        workspace.inspect("target")

    restarted = LocalErasureWorkspace(path)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE unexpected (data TEXT)")
    with pytest.raises(WorkspaceError, match="not a recognized"):
        restarted.inspect("target")


def test_tampered_approval_cannot_execute(tmp_path: Path) -> None:
    path = tmp_path / "workspace.sqlite"
    workspace = LocalErasureWorkspace.initialize(path)
    workspace.put("target", "r1", "data")
    plan_id, digest = _plan_fields(workspace.prepare("target"))
    workspace.approve(plan_id, digest)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "UPDATE erasure_plans SET approved_digest = ? WHERE plan_id = ?",
            ("sha256:" + "f" * 64, plan_id),
        )
    with pytest.raises(WorkspaceError, match="integrity check"):
        workspace.execute(plan_id)
    with pytest.raises(WorkspaceError, match="integrity check"):
        workspace.verify(plan_id)
    assert workspace.inspect("target")["tombstone_present"] is False
