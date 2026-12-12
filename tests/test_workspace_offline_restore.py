from __future__ import annotations

import sqlite3
import stat
from contextlib import closing
from pathlib import Path
from typing import cast

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from erasemap.recovery_journal import (
    RecoveryJournal,
    check_recovery_journal,
    journal_sha256,
    seal_recovery_journal,
)
from erasemap.workspace import LocalErasureWorkspace, WorkspaceError

_STORES = ("records", "projection", "managed_snapshot")


def _prepare(workspace: LocalErasureWorkspace, subject: str, *, approve: bool = True) -> str:
    plan = workspace.prepare(subject)
    plan_id = cast(str, plan["plan_id"])
    if approve:
        workspace.approve(plan_id, cast(str, plan["plan_digest"]))
    return plan_id


def _restore(
    backup: Path, destination: Path, raw_journal: bytes, key: Ed25519PrivateKey
) -> dict[str, object]:
    return LocalErasureWorkspace.restore_from_journal(
        backup,
        destination,
        raw_journal=raw_journal,
        public_key=key.public_key(),
        expected_sha256=journal_sha256(raw_journal),
    )


def _retained_rows(path: Path) -> dict[str, list[tuple[bytes, bytes, bytes, bytes]]]:
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as db:
        db.text_factory = bytes
        return {
            store: db.execute(
                f"SELECT * FROM {store} WHERE subject_id = 'retain' ORDER BY record_id"
            ).fetchall()
            for store in _STORES
        }


def test_restores_old_backup_after_live_file_is_lost(tmp_path: Path) -> None:
    live = tmp_path / "live.sqlite"
    backup = tmp_path / "backup ? #.sqlite"
    destination = tmp_path / "recovered.sqlite"
    workspace = LocalErasureWorkspace.initialize(live)
    workspace.put("first", "sample", "first private payload")
    workspace.put("second", "sample", "second private payload")
    retained_payload = "retained café 💾\x00\n"
    workspace.put("retain", "sample", retained_payload)
    assert workspace.snapshot() == 3
    first = _prepare(workspace, "first")
    approved = _prepare(workspace, "retain")
    pending = _prepare(workspace, "retain", approve=False)
    workspace.backup(backup)
    original = backup.read_bytes()
    retained = _retained_rows(backup)

    workspace.execute(first)
    second = _prepare(workspace, "second")
    workspace.execute(second)
    workspace.put("retain", "sample", "newer live data outside the backup")
    key = Ed25519PrivateKey.generate()
    raw = workspace.export_recovery_journal(key)
    journal = check_recovery_journal(raw, key.public_key(), journal_sha256(raw))
    assert {plan["plan_id"] for plan in journal.plans} == {first, second}
    assert b"private payload" not in raw
    assert b"retained" not in raw
    assert approved.encode() not in raw
    assert pending.encode() not in raw
    live.unlink()

    assert _restore(backup, destination, raw, key) == {
        "restored": True,
        "tombstones_applied": 2,
        "erased_counts": dict.fromkeys(_STORES, 2),
        "discarded_plans": 2,
    }
    assert not live.exists()
    assert backup.read_bytes() == original
    assert stat.S_IMODE(destination.stat().st_mode) == 0o600
    assert _retained_rows(destination) == retained
    assert retained["records"][0][2] == retained_payload.encode()
    assert b"private payload" not in destination.read_bytes()
    assert list(tmp_path.glob(".erasemap-*")) == []

    recovered = LocalErasureWorkspace(destination)
    assert recovered.replay() == 1
    for plan_id in (first, second):
        proof = recovered.verify(plan_id)
        assert proof["verdict"] == "COMPLETE_WITHIN_ENVELOPE"
        assert proof["counts"] == dict.fromkeys(_STORES, 0)
        assert proof["tombstone_matches_plan"] is True
        assert proof["replay_eligible"] == 0
    for plan_id in (approved, pending):
        with pytest.raises(WorkspaceError, match="was not found"):
            recovered.execute(plan_id)
    with pytest.raises(WorkspaceError, match="tombstone"):
        recovered.put("first", "sample", "resurrection attempt")
    assert _retained_rows(destination) == retained


def test_wrong_key_and_old_journal_cannot_publish_against_latest_pin(tmp_path: Path) -> None:
    live = tmp_path / "live.sqlite"
    backup = tmp_path / "backup.sqlite"
    destination = tmp_path / "recovered.sqlite"
    workspace = LocalErasureWorkspace.initialize(live)
    workspace.put("target", "record", "private data")
    workspace.backup(backup)
    key = Ed25519PrivateKey.generate()
    stale = workspace.export_recovery_journal(key)
    workspace.execute(_prepare(workspace, "target"))
    latest = workspace.export_recovery_journal(key)
    live.unlink()

    for raw, public_key, error in (
        (latest, Ed25519PrivateKey.generate().public_key(), "signature"),
        (stale, key.public_key(), "checksum"),
    ):
        with pytest.raises(WorkspaceError, match=error):
            LocalErasureWorkspace.restore_from_journal(
                backup,
                destination,
                raw_journal=raw,
                public_key=public_key,
                expected_sha256=journal_sha256(latest),
            )
        assert not destination.exists()
        assert list(tmp_path.glob(".erasemap-*")) == []


def test_backup_rejects_even_authentic_ledger_rollback(tmp_path: Path) -> None:
    live = tmp_path / "live.sqlite"
    backup = tmp_path / "backup.sqlite"
    destination = tmp_path / "recovered.sqlite"
    workspace = LocalErasureWorkspace.initialize(live)
    workspace.put("first", "record", "private data")
    workspace.put("second", "record", "private data")
    workspace.execute(_prepare(workspace, "first"))
    key = Ed25519PrivateKey.generate()
    stale = workspace.export_recovery_journal(key)
    workspace.execute(_prepare(workspace, "second"))
    workspace.backup(backup)
    live.unlink()

    with pytest.raises(WorkspaceError, match="ledger does not match the backup"):
        _restore(backup, destination, stale, key)
    assert not destination.exists()
    assert list(tmp_path.glob(".erasemap-*")) == []


def test_rejects_foreign_backup_and_invalid_paths(tmp_path: Path) -> None:
    live = tmp_path / "live.sqlite"
    backup = tmp_path / "backup.sqlite"
    foreign = tmp_path / "foreign.sqlite"
    destination = tmp_path / "recovered.sqlite"
    workspace = LocalErasureWorkspace.initialize(live)
    workspace.backup(backup)
    LocalErasureWorkspace.initialize(foreign)
    key = Ed25519PrivateKey.generate()
    signed = workspace.export_recovery_journal(key)
    live.unlink()
    link = tmp_path / "link.sqlite"
    link.symlink_to(backup)
    dead_link = tmp_path / "dead.sqlite"
    dead_link.symlink_to(destination)
    sidecar = tmp_path / "backup.sqlite-wal"
    sidecar.touch()

    for source, output, error in (
        (foreign, destination, "different workspace lineage"),
        (link, destination, "existing regular file"),
        (backup, backup, "new file"),
        (backup, dead_link, "new file"),
        (backup, destination, "standalone SQLite file"),
    ):
        with pytest.raises(WorkspaceError, match=error):
            _restore(source, output, signed, key)
        assert not destination.exists()
        assert list(tmp_path.glob(".erasemap-*")) == []
    assert dead_link.is_symlink()


def test_requires_consistent_plans_in_export_and_restore(tmp_path: Path) -> None:
    live = tmp_path / "live.sqlite"
    backup = tmp_path / "backup.sqlite"
    destination = tmp_path / "recovered.sqlite"
    workspace = LocalErasureWorkspace.initialize(live)
    workspace.put("target", "record", "private data")
    workspace.backup(backup)
    workspace.execute(_prepare(workspace, "target"))
    key = Ed25519PrivateKey.generate()
    raw = workspace.export_recovery_journal(key)
    journal = check_recovery_journal(raw, key.public_key(), journal_sha256(raw))

    with closing(sqlite3.connect(live)) as db, db:
        db.execute("DELETE FROM tombstones")
    with pytest.raises(WorkspaceError, match="missing its deletion tombstone"):
        workspace.export_recovery_journal(key)
    live.unlink()

    bad_plan = {**journal.plans[0], "records": 9}
    signed_bad_plan = seal_recovery_journal(
        RecoveryJournal(journal.workspace_id, (bad_plan,), journal.issued_at), key
    )
    with pytest.raises(WorkspaceError, match="inconsistent erasure plan"):
        _restore(backup, destination, signed_bad_plan, key)
    assert not destination.exists()
    assert list(tmp_path.glob(".erasemap-*")) == []
