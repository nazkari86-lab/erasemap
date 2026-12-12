from __future__ import annotations

import os
import sqlite3
import stat
from contextlib import closing
from pathlib import Path
from typing import cast

import pytest

from erasemap.workspace import LocalErasureWorkspace, WorkspaceError

_STORES = ("records", "projection", "managed_snapshot")
_ONE_COPY_EACH = dict.fromkeys(_STORES, 1)
_EMPTY = dict.fromkeys(_STORES, 0)


def _prepare(workspace: LocalErasureWorkspace, subject: str, *, approve: bool) -> str:
    plan = workspace.prepare(subject)
    plan_id = cast(str, plan["plan_id"])
    if approve:
        workspace.approve(plan_id, cast(str, plan["plan_digest"]))
    return plan_id


def _rows(path: Path) -> dict[str, list[tuple[str, str]]]:
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as db:
        return {
            store: db.execute(f"SELECT subject_id, payload FROM {store} ORDER BY 1").fetchall()
            for store in _STORES
        }


def _workspace_with_two_subjects(path: Path) -> LocalErasureWorkspace:
    workspace = LocalErasureWorkspace.initialize(path)
    workspace.put("target", "shared", "target payload")
    workspace.put("retain", "shared", "retained payload")
    assert workspace.snapshot() == 2
    return workspace


def test_restores_older_snapshot_without_resurrecting_data_or_approvals(tmp_path: Path) -> None:
    live = tmp_path / "live.sqlite"
    backup = tmp_path / "backup ? #.sqlite"
    restored_path = tmp_path / "restored.sqlite"
    workspace = _workspace_with_two_subjects(live)
    workspace.put("already-erased", "r1", "earlier target")
    earlier = _prepare(workspace, "already-erased", approve=True)
    workspace.execute(earlier)
    target = _prepare(workspace, "target", approve=True)
    approved = _prepare(workspace, "retain", approve=True)
    pending = _prepare(workspace, "retain", approve=False)
    assert workspace.backup(backup) == {"backed_up": True}
    with pytest.raises(WorkspaceError, match="not a recognized"):
        LocalErasureWorkspace(backup)
    assert stat.S_IMODE(backup.stat().st_mode) == 0o600
    assert _rows(backup) == {
        store: [("retain", "retained payload"), ("target", "target payload")] for store in _STORES
    }

    workspace.execute(target)
    workspace.put("retain", "shared", "newer live payload")
    live_only = _prepare(workspace, "retain", approve=True)
    originals = [item.read_bytes() for item in (live, backup)]
    assert workspace.restore(backup, restored_path) == {
        "restored": True,
        "tombstones_applied": 2,
        "erased_counts": _ONE_COPY_EACH,
        "discarded_plans": 2,
    }
    assert [item.read_bytes() for item in (live, backup)] == originals
    assert stat.S_IMODE(restored_path.stat().st_mode) == 0o600
    assert _rows(restored_path) == {store: [("retain", "retained payload")] for store in _STORES}
    assert list(tmp_path.glob(".erasemap-*")) == []

    restarted = LocalErasureWorkspace(restored_path)
    assert restarted.replay() == 1
    for plan_id in (target, earlier):
        result = restarted.verify(plan_id)
        assert result["verdict"] == "COMPLETE_WITHIN_ENVELOPE"
        assert result["counts"] == _EMPTY
        assert result["tombstone_matches_plan"] is True
        assert result["replay_eligible"] == 0
    for plan_id in (approved, pending, live_only):
        with pytest.raises(WorkspaceError, match="was not found"):
            restarted.execute(plan_id)
    assert restarted.inspect("retain")["counts"] == _ONE_COPY_EACH
    with pytest.raises(WorkspaceError, match="tombstone"):
        restarted.put("target", "shared", "resurrection attempt")


def test_online_backup_includes_committed_wal_rows(tmp_path: Path) -> None:
    live = tmp_path / "live.sqlite"
    workspace = LocalErasureWorkspace.initialize(live)
    with closing(sqlite3.connect(live)) as connection:
        assert connection.execute("PRAGMA journal_mode = WAL").fetchone() == ("wal",)
        connection.execute("BEGIN")
        assert connection.execute("SELECT count(*) FROM records").fetchone() == (0,)
        workspace.put("target", "r1", "committed row")
        assert live.with_name(f"{live.name}-wal").stat().st_size > 32
        assert b"committed row" not in live.read_bytes()

        backup = tmp_path / "backup.sqlite"
        workspace.backup(backup)
        assert _rows(backup)["records"] == [("target", "committed row")]
        assert not backup.with_name(f"{backup.name}-wal").exists()
        assert not backup.with_name(f"{backup.name}-shm").exists()


@pytest.mark.parametrize("conflicting", [False, True])
def test_rejects_unknown_or_conflicting_backup_tombstone(tmp_path: Path, conflicting: bool) -> None:
    live = tmp_path / "live.sqlite"
    authority = _workspace_with_two_subjects(live)
    fork_path = tmp_path / "fork.sqlite"
    with closing(sqlite3.connect(live)) as source, closing(sqlite3.connect(fork_path)) as fork_db:
        source.backup(fork_db)
    fork = LocalErasureWorkspace(fork_path)
    fork.execute(_prepare(fork, "target", approve=True))
    if conflicting:
        authority.execute(_prepare(authority, "target", approve=True))

    backup = tmp_path / "fork-backup.sqlite"
    fork.backup(backup)
    destination = tmp_path / "refused.sqlite"
    with pytest.raises(WorkspaceError, match="ledger does not match"):
        authority.restore(backup, destination)
    assert not destination.exists()
    assert list(tmp_path.glob(".erasemap-*")) == []


@pytest.mark.parametrize(
    ("tampering", "error"),
    [
        ("DELETE FROM tombstones", "missing its deletion tombstone"),
        ("UPDATE erasure_plans SET approved_digest = 'altered'", "plan failed its integrity check"),
    ],
)
def test_rejects_an_inconsistent_live_ledger(tmp_path: Path, tampering: str, error: str) -> None:
    live = tmp_path / "live.sqlite"
    authority = _workspace_with_two_subjects(live)
    backup = tmp_path / "backup.sqlite"
    authority.backup(backup)
    authority.execute(_prepare(authority, "target", approve=True))
    with closing(sqlite3.connect(live)) as connection, connection:
        connection.execute(tampering)

    destination = tmp_path / "refused.sqlite"
    with pytest.raises(WorkspaceError, match=error):
        authority.restore(backup, destination)
    assert not destination.exists()
    assert list(tmp_path.glob(".erasemap-*")) == []


def test_accepts_a_standalone_legacy_sqlite_snapshot(tmp_path: Path) -> None:
    live = tmp_path / "live.sqlite"
    workspace = _workspace_with_two_subjects(live)
    legacy = tmp_path / "legacy.sqlite"
    with closing(sqlite3.connect(live)) as source, closing(sqlite3.connect(legacy)) as backup:
        source.backup(backup)
    workspace.execute(_prepare(workspace, "target", approve=True))
    restored = tmp_path / "restored.sqlite"
    assert workspace.restore(legacy, restored)["erased_counts"] == _ONE_COPY_EACH
    assert _rows(restored) == {store: [("retain", "retained payload")] for store in _STORES}


def test_rejects_invalid_sources_and_occupied_destinations(tmp_path: Path) -> None:
    live = tmp_path / "live.sqlite"
    authority = _workspace_with_two_subjects(live)
    backup = tmp_path / "backup.sqlite"
    authority.backup(backup)
    foreign = tmp_path / "foreign.sqlite"
    LocalErasureWorkspace.initialize(foreign)
    corrupt = tmp_path / "corrupt.sqlite"
    corrupt.write_bytes(b"not SQLite data")
    symlink = tmp_path / "symlink.sqlite"
    symlink.symlink_to(backup)
    destination = tmp_path / "restored.sqlite"
    for source, error in (
        (foreign, "different workspace lineage"),
        (corrupt, "database could not complete"),
        (symlink, "existing regular file"),
        (live, "separate from the live workspace"),
    ):
        with pytest.raises(WorkspaceError, match=error):
            authority.restore(source, destination)
        assert not destination.exists()

    for occupied in (backup, symlink):
        with pytest.raises(WorkspaceError, match="new file"):
            authority.restore(backup, occupied)
        with pytest.raises(WorkspaceError, match="new file"):
            authority.backup(occupied)
    destination.with_name(f"{destination.name}-wal").touch()
    with pytest.raises(WorkspaceError, match="SQLite sidecars"):
        authority.restore(backup, destination)
    assert not destination.exists()


def test_restore_locks_live_ledger_through_no_overwrite_publication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    live = tmp_path / "live.sqlite"
    authority = _workspace_with_two_subjects(live)
    backup = tmp_path / "backup.sqlite"
    authority.backup(backup)
    restored = tmp_path / "restored.sqlite"
    link = os.link

    def compete(source: Path, destination: Path) -> None:
        assert destination == restored
        assert not destination.exists()
        assert stat.S_IMODE(source.parent.stat().st_mode) == 0o700
        with closing(sqlite3.connect(live, timeout=0)) as writer:
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                writer.execute("BEGIN IMMEDIATE")
        destination.write_text("competing file", encoding="utf-8")
        link(source, destination)

    monkeypatch.setattr("erasemap.workspace.os.link", compete)
    with pytest.raises(WorkspaceError, match="new file"):
        authority.restore(backup, restored)
    assert restored.read_text(encoding="utf-8") == "competing file"
    assert list(tmp_path.glob(".erasemap-*")) == []
