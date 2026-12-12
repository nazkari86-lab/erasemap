from __future__ import annotations

import hashlib
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import cast

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from erasemap.recovery_journal import journal_sha256
from erasemap.workspace import LocalErasureWorkspace, WorkspaceError

_STORES = ("records", "projection", "managed_snapshot")
_TABLES = (*_STORES, "workspace_identity", "erasure_plans", "tombstones")
_HISTORICAL_MARKER = "synthetic-compaction-residual-7e16eff5"
_TARGET_PAYLOAD = "synthetic-target-payload-6d5d5bd2"


def _prepare(workspace: LocalErasureWorkspace, subject: str, *, approve: bool = True) -> str:
    plan = workspace.prepare(subject)
    plan_id = cast(str, plan["plan_id"])
    if approve:
        workspace.approve(plan_id, cast(str, plan["plan_digest"]))
    return plan_id


def _workspace(path: Path) -> LocalErasureWorkspace:
    workspace = LocalErasureWorkspace.initialize(path)
    workspace.put("target", "shared", _TARGET_PAYLOAD)
    workspace.put("retain", "shared", "retained café 💾\x00\n")
    workspace.put("earlier", "record", "earlier target data")
    assert workspace.snapshot() == 3
    workspace.execute(_prepare(workspace, "earlier"))
    return workspace


def _add_deleted_payload(path: Path, *, overflow: bool = True) -> None:
    # Simulate a historical SQLite writer that did not clear deleted bytes.
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA secure_delete = OFF").fetchone() == (0,)
        page_size = db.execute("PRAGMA page_size").fetchone()[0]
        repetitions = 4 * page_size // len(_HISTORICAL_MARKER) if overflow else 1
        with db:
            db.execute(
                "INSERT INTO records VALUES (?, ?, ?, ?)",
                ("disposable", "record", _HISTORICAL_MARKER * repetitions, "fixture-revision"),
            )
        with db:
            db.execute("DELETE FROM records WHERE subject_id = 'disposable'")
        assert db.execute(
            "SELECT count(*) FROM records WHERE subject_id = 'disposable'"
        ).fetchone() == (0,)
        assert bool(db.execute("PRAGMA freelist_count").fetchone()[0]) is overflow
    assert _HISTORICAL_MARKER.encode() in path.read_bytes()


def _logical_rows(path: Path) -> dict[str, list[tuple[object, ...]]]:
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as db:
        return {
            table: db.execute(f"SELECT * FROM {table} ORDER BY 1, 2").fetchall()
            for table in _TABLES
        }


def _assert_standalone(path: Path) -> None:
    for suffix in ("-wal", "-shm", "-journal"):
        assert not path.with_name(path.name + suffix).exists()
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as db:
        assert db.execute("PRAGMA journal_mode").fetchone() == ("delete",)
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def _assert_marker_removed(path: Path) -> None:
    lingering = _HISTORICAL_MARKER.encode() in path.read_bytes()
    assert not lingering, "The published file contains the deleted historical payload."


@pytest.mark.parametrize("overflow", [False, True], ids=["inside-page", "freelist"])
def test_backup_rebuilds_historical_deleted_payloads_without_changing_rows(
    tmp_path: Path, overflow: bool
) -> None:
    live = tmp_path / "live.sqlite"
    backup = tmp_path / "backup.sqlite"
    workspace = _workspace(live)
    _prepare(workspace, "retain", approve=False)
    expected = _logical_rows(live)
    _add_deleted_payload(live, overflow=overflow)
    original = live.read_bytes()

    assert workspace.backup(backup) == {"backed_up": True}

    _assert_marker_removed(backup)
    assert live.read_bytes() == original
    _assert_standalone(backup)
    assert _logical_rows(backup) == expected
    with pytest.raises(WorkspaceError, match="not a recognized"):
        LocalErasureWorkspace(backup)
    assert list(tmp_path.glob(".erasemap-*")) == []


@pytest.mark.parametrize("offline", [False, True], ids=["live-ledger", "signed-journal"])
def test_restore_rebuilds_historical_deleted_payloads_from_legacy_backup(
    tmp_path: Path, offline: bool
) -> None:
    live = tmp_path / "live.sqlite"
    legacy_backup = tmp_path / "legacy.sqlite"
    destination = tmp_path / "restored.sqlite"
    workspace = _workspace(live)
    target = _prepare(workspace, "target")
    pending = _prepare(workspace, "retain", approve=False)
    with closing(sqlite3.connect(live)) as source, closing(sqlite3.connect(legacy_backup)) as copy:
        source.backup(copy)
    _add_deleted_payload(legacy_backup)
    original_backup = legacy_backup.read_bytes()
    assert _TARGET_PAYLOAD.encode() in original_backup
    backup_rows = _logical_rows(legacy_backup)

    workspace.execute(target)
    workspace.put("retain", "shared", "newer live payload")
    original_live = live.read_bytes()
    authority_rows = _logical_rows(live)
    expected = {
        **backup_rows,
        **{store: [row for row in backup_rows[store] if row[0] == "retain"] for store in _STORES},
        "erasure_plans": [row for row in authority_rows["erasure_plans"] if row[0] != pending],
        "tombstones": authority_rows["tombstones"],
    }

    expected_result: dict[str, object] = {
        "restored": True,
        "tombstones_applied": 2,
        "erased_counts": dict.fromkeys(_STORES, 1),
        "discarded_plans": 1,
    }
    if offline:
        key = Ed25519PrivateKey.generate()
        raw = workspace.export_recovery_journal(key, backup_path=legacy_backup)
        digest = journal_sha256(raw)
        expected_result["verified_backup_sha256"] = (
            "sha256:" + hashlib.sha256(original_backup).hexdigest()
        )
        live.unlink()
        result = LocalErasureWorkspace.restore_from_journal(
            legacy_backup,
            destination,
            raw_journal=raw,
            public_key=key.public_key(),
            expected_sha256=digest,
            require_backup_binding=True,
        )
        assert not live.exists()
    else:
        result = workspace.restore(legacy_backup, destination)
        assert live.read_bytes() == original_live

    assert result == expected_result
    _assert_marker_removed(destination)
    assert _TARGET_PAYLOAD.encode() not in destination.read_bytes()
    assert original_backup == legacy_backup.read_bytes()
    _assert_standalone(destination)
    assert list(tmp_path.glob(".erasemap-*")) == []
    assert _logical_rows(destination) == expected

    restored = LocalErasureWorkspace(destination)
    assert restored.replay() == 1
    assert _logical_rows(destination) == expected
    proof = restored.verify(target)
    assert proof["verdict"] == "COMPLETE_WITHIN_ENVELOPE"
    assert proof["tombstone_matches_plan"] is True
    assert proof["replay_eligible"] == 0


@pytest.mark.parametrize("operation", ["backup", "restore", "signed-journal"])
def test_rebuild_failure_does_not_publish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    live = tmp_path / "live.sqlite"
    backup = tmp_path / "backup.sqlite"
    destination = tmp_path / "destination.sqlite"
    workspace = _workspace(live)
    workspace.backup(backup)
    key = Ed25519PrivateKey.generate()
    raw = workspace.export_recovery_journal(key, backup_path=backup)
    originals = [path.read_bytes() for path in (live, backup)]

    def fail_rebuild(staged: Path) -> None:
        assert staged.is_file()
        assert not destination.exists()
        raise WorkspaceError("Injected SQLite rebuild failure")

    monkeypatch.setattr("erasemap.workspace._rebuild_staged_database", fail_rebuild)
    with pytest.raises(WorkspaceError, match="Injected SQLite rebuild failure"):
        if operation == "backup":
            workspace.backup(destination)
        elif operation == "restore":
            workspace.restore(backup, destination)
        else:
            LocalErasureWorkspace.restore_from_journal(
                backup,
                destination,
                raw_journal=raw,
                public_key=key.public_key(),
                expected_sha256=journal_sha256(raw),
                require_backup_binding=True,
            )

    assert not destination.exists()
    assert list(tmp_path.glob(".erasemap-*")) == []
    assert [path.read_bytes() for path in (live, backup)] == originals
