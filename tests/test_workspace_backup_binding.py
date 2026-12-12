from __future__ import annotations

import hashlib
import os
import shutil
import sqlite3
import stat
from contextlib import closing
from pathlib import Path
from typing import cast

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import erasemap.workspace as workspace_module
from erasemap.recovery_journal import check_recovery_journal, journal_sha256
from erasemap.workspace import LocalErasureWorkspace, WorkspaceError

_STORES = ("records", "projection", "managed_snapshot")


def _restore(
    backup: Path,
    destination: Path,
    raw: bytes,
    key: Ed25519PrivateKey,
    *,
    require_binding: bool = False,
) -> dict[str, object]:
    return LocalErasureWorkspace.restore_from_journal(
        backup,
        destination,
        raw_journal=raw,
        public_key=key.public_key(),
        expected_sha256=journal_sha256(raw),
        require_backup_binding=require_binding,
    )


def _delete(workspace: LocalErasureWorkspace, subject: str) -> str:
    plan = workspace.prepare(subject)
    plan_id = cast(str, plan["plan_id"])
    workspace.approve(plan_id, cast(str, plan["plan_digest"]))
    workspace.execute(plan_id)
    return plan_id


def _store_rows(path: Path) -> dict[str, list[tuple[bytes, ...]]]:
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as db:
        db.text_factory = bytes
        return {
            store: db.execute(f"SELECT * FROM {store} ORDER BY subject_id, record_id").fetchall()
            for store in _STORES
        }


def test_bound_restore_survives_loss_of_live_workspace_and_preserves_rows(tmp_path: Path) -> None:
    live = tmp_path / "live.sqlite"
    backup = tmp_path / "backup ? #.sqlite"
    output = tmp_path / "recovered.sqlite"
    workspace = LocalErasureWorkspace.initialize(live)
    workspace.put("erase", "item", "private payload")
    retained = "retained café 💾\x00\n"
    workspace.put("retain", "item", retained)
    assert workspace.snapshot() == 2
    workspace.backup(backup)
    source_bytes = backup.read_bytes()
    retained_rows = {store: [rows[1]] for store, rows in _store_rows(backup).items()}
    target_plan = _delete(workspace, "erase")
    workspace.put("retain", "item", "only present in the live workspace")
    key = Ed25519PrivateKey.generate()
    raw = workspace.export_recovery_journal(key, backup_path=backup)
    digest = "sha256:" + hashlib.sha256(source_bytes).hexdigest()
    journal = check_recovery_journal(raw, key.public_key(), journal_sha256(raw))
    assert journal.backup_sha256 == digest
    assert b"private payload" not in raw
    live.unlink()

    assert _restore(backup, output, raw, key, require_binding=True) == {
        "restored": True,
        "tombstones_applied": 1,
        "erased_counts": dict.fromkeys(_STORES, 1),
        "discarded_plans": 0,
        "verified_backup_sha256": digest,
    }
    assert backup.read_bytes() == source_bytes
    assert b"private payload" not in output.read_bytes()
    assert list(tmp_path.glob(".erasemap-*")) == []
    assert stat.S_IMODE(output.stat().st_mode) == 0o600
    assert _store_rows(output) == retained_rows
    assert retained_rows["records"][0][2] == retained.encode()
    recovered = LocalErasureWorkspace(output)
    assert recovered.replay() == 1
    assert recovered.verify(target_plan)["verdict"] == "COMPLETE_WITHIN_ENVELOPE"
    assert _store_rows(output) == retained_rows


@pytest.mark.parametrize("substitute", ["edited retained data", "second same-lineage backup"])
def test_bound_restore_refuses_valid_same_lineage_changes_before_sqlite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, substitute: str
) -> None:
    live = tmp_path / "live.sqlite"
    backup = tmp_path / "original.sqlite"
    altered = tmp_path / "different.sqlite"
    output = tmp_path / "recovered.sqlite"
    workspace = LocalErasureWorkspace.initialize(live)
    workspace.put("retain", "item", "original retained payload")
    workspace.backup(backup)
    key = Ed25519PrivateKey.generate()
    raw = workspace.export_recovery_journal(key, backup_path=backup)

    if substitute == "edited retained data":
        shutil.copyfile(backup, altered)
        with closing(sqlite3.connect(altered)) as db, db:
            db.execute("UPDATE records SET payload = ?", (substitute,))
    else:
        workspace.put("retain", "item", substitute)
        workspace.backup(altered)
    legacy = workspace.export_recovery_journal(key)
    live.unlink()
    legacy_output = tmp_path / "legacy.sqlite"
    assert _restore(altered, legacy_output, legacy, key)["restored"] is True
    assert _store_rows(legacy_output)["records"][0][2] == substitute.encode()

    def forbid_sqlite(*args: object, **kwargs: object) -> None:
        pytest.fail("SQLite was opened before the backup checksum matched.")

    monkeypatch.setattr(workspace_module.sqlite3, "connect", forbid_sqlite)
    with pytest.raises(WorkspaceError, match="backup SHA-256 checksum"):
        _restore(altered, output, raw, key)
    assert not output.exists()
    assert list(tmp_path.glob(".erasemap-*")) == []


def test_bound_restore_reads_the_verified_private_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    live = tmp_path / "live.sqlite"
    backup = tmp_path / "backup.sqlite"
    output = tmp_path / "recovered.sqlite"
    workspace = LocalErasureWorkspace.initialize(live)
    workspace.put("retain", "item", "original retained payload")
    workspace.backup(backup)
    key = Ed25519PrivateKey.generate()
    raw = workspace.export_recovery_journal(key, backup_path=backup)
    original_bytes = backup.read_bytes()
    live.unlink()
    original_restore = workspace_module._restore_staged_database

    def replace_input_after_hash(
        staged_backup: Path,
        identity: tuple[int, int],
        staged_output: Path,
        workspace_id: str,
        ledger: dict[str, workspace_module._Plan],
    ) -> dict[str, object]:
        assert staged_backup != backup
        assert staged_backup.parent == staged_output.parent
        assert stat.S_IMODE(staged_backup.parent.stat().st_mode) == 0o700
        assert stat.S_IMODE(staged_backup.stat().st_mode) == 0o600
        assert staged_backup.read_bytes() == original_bytes
        backup.write_bytes(b"replacement after hashing")
        return original_restore(staged_backup, identity, staged_output, workspace_id, ledger)

    monkeypatch.setattr(workspace_module, "_restore_staged_database", replace_input_after_hash)
    assert _restore(backup, output, raw, key)["restored"] is True
    assert _store_rows(output)["records"][0][2] == b"original retained payload"
    assert list(tmp_path.glob(".erasemap-*")) == []


def test_strict_restore_refuses_an_authentic_unbound_journal(tmp_path: Path) -> None:
    live = tmp_path / "live.sqlite"
    backup = tmp_path / "backup.sqlite"
    output = tmp_path / "recovered.sqlite"
    workspace = LocalErasureWorkspace.initialize(live)
    workspace.backup(backup)
    key = Ed25519PrivateKey.generate()
    raw = workspace.export_recovery_journal(key)
    live.unlink()

    with pytest.raises(WorkspaceError, match="signed backup binding is required"):
        _restore(backup, output, raw, key, require_binding=True)
    assert not output.exists()
    assert list(tmp_path.glob(".erasemap-*")) == []
    assert "verified_backup_sha256" not in _restore(backup, output, raw, key)


def test_bound_checkpoint_refuses_foreign_or_divergent_backup(tmp_path: Path) -> None:
    workspace = LocalErasureWorkspace.initialize(tmp_path / "live.sqlite")
    workspace.put("erase", "item", "payload")
    original = tmp_path / "old.sqlite"
    workspace.backup(original)
    fork_path = tmp_path / "fork.sqlite"
    workspace.restore(original, fork_path)
    fork = LocalErasureWorkspace(fork_path)
    _delete(fork, "erase")
    forked_backup = tmp_path / "fork-backup.sqlite"
    fork.backup(forked_backup)
    foreign_backup = tmp_path / "foreign-backup.sqlite"
    LocalErasureWorkspace.initialize(tmp_path / "foreign.sqlite").backup(foreign_backup)
    key = Ed25519PrivateKey.generate()

    for backup, error in (
        (forked_backup, "ledger does not match the backup"),
        (foreign_backup, "different workspace lineage"),
    ):
        with pytest.raises(WorkspaceError, match=error):
            workspace.export_recovery_journal(key, backup_path=backup)


def test_bound_paths_refuse_live_links_and_sidecars(tmp_path: Path) -> None:
    live = tmp_path / "live.sqlite"
    backup = tmp_path / "backup.sqlite"
    output = tmp_path / "recovered.sqlite"
    workspace = LocalErasureWorkspace.initialize(live)
    workspace.backup(backup)
    key = Ed25519PrivateKey.generate()
    raw = workspace.export_recovery_journal(key, backup_path=backup)
    hard_link = tmp_path / "hard-link.sqlite"
    os.link(live, hard_link)
    symlink = tmp_path / "backup-link.sqlite"
    symlink.symlink_to(backup)
    backup.with_name(backup.name + "-wal").symlink_to(tmp_path / "missing")

    for path, error in (
        (live, "separate from the live workspace"),
        (hard_link, "separate from the live workspace"),
        (symlink, "existing regular file"),
        (backup, "standalone SQLite file"),
    ):
        with pytest.raises(WorkspaceError, match=error):
            workspace.export_recovery_journal(key, backup_path=path)
    live.unlink()
    for path, error in ((symlink, "existing regular file"), (backup, "standalone SQLite file")):
        with pytest.raises(WorkspaceError, match=error):
            _restore(path, output, raw, key)
        assert not output.exists()
        assert list(tmp_path.glob(".erasemap-*")) == []
