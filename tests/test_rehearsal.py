from __future__ import annotations

import json
import os
import sqlite3
import stat
from contextlib import closing
from pathlib import Path
from typing import Any, cast

import pytest

from erasemap import rehearsal
from erasemap.cli import main
from erasemap.workspace import LocalErasureWorkspace

_STORES = ("records", "projection", "managed_snapshot")


def _delete(workspace: LocalErasureWorkspace, subject: str) -> str:
    plan = workspace.prepare(subject)
    plan_id = cast(str, plan["plan_id"])
    workspace.approve(plan_id, cast(str, plan["plan_digest"]))
    workspace.execute(plan_id)
    return plan_id


def _run(
    live: Path, backup: Path, capsys: pytest.CaptureFixture[str], code: int = 0
) -> dict[str, Any]:
    assert main(["workspace", "--db", str(live), "rehearse", "--backup", str(backup)]) == code
    captured = capsys.readouterr()
    assert not captured.err
    return cast(dict[str, Any], json.loads(captured.out))


def _pair(live: Path, old: Path) -> LocalErasureWorkspace:
    workspace = LocalErasureWorkspace.initialize(live)
    workspace.put("erased-private", "same-key-private", "private target value")
    workspace.put("kept-private", "same-key-private", "private retained value")
    workspace.snapshot()
    workspace.backup(old)
    return workspace


def test_rehearsal_compares_one_backup_and_preserves_inputs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    live = tmp_path / "PRIVATE-live?#.db"
    old = tmp_path / "PRIVATE-old?#.db"
    workspace = LocalErasureWorkspace.initialize(live)
    workspace.put("prior-target", "prior-record", "erased before backup")
    _delete(workspace, "prior-target")
    workspace.put("erased-private", "shared-private", "private target value")
    workspace.put("kept-private", "shared-private", "old snapshot value")
    workspace.put("kept-private", "snapshot-only", "saved in snapshot")
    workspace.snapshot()
    workspace.put("kept-private", "shared-private", "newer primary value")
    workspace.put("kept-private", "projection-only", "independent projection")
    workspace.put("kept-private", "primary-only", "independent primary")
    # Represent a backup with incomplete projections and recoverable primary rows.
    with closing(sqlite3.connect(live)) as db, db:
        db.execute("DELETE FROM records WHERE record_id IN ('snapshot-only', 'projection-only')")
        db.execute("DELETE FROM projection WHERE record_id IN ('snapshot-only', 'primary-only')")
        db.execute(
            "UPDATE projection SET payload = 'stale' WHERE subject_id = 'kept-private' "
            "AND record_id = 'shared-private'"
        )
    workspace.backup(old)
    plan_id = _delete(workspace, "erased-private")
    workspace.put("kept-private", "shared-private", "live only new revision")
    before = [path.read_bytes() for path in (live, old)]
    result = _run(live, old, capsys)
    assert [path.read_bytes() for path in (live, old)] == before
    assert set(tmp_path.iterdir()) == {live, old}
    assert result == {
        "verdict": "PASS",
        "tombstoned_subjects": 2,
        "unguarded_exposed_subjects": 1,
        "ledger_mismatches": 0,
        "stores": {
            store: {
                "unguarded_target_rows": 1,
                "guarded_target_rows": 0,
                "retained_expected": retained,
                "retained_exact": retained,
                "retained_unexpected": 0,
            }
            for store, retained in zip(_STORES, (3, 3, 2), strict=True)
        },
    }
    for sensitive in ("private", "PRIVATE", "prior-target", "stale", plan_id):
        assert sensitive not in json.dumps(result)


@pytest.mark.parametrize("empty_control", ["target", "retained"])
def test_rehearsal_needs_positive_controls(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], empty_control: str
) -> None:
    live, old = tmp_path / "live.db", tmp_path / "old.db"
    workspace = _pair(live, old)
    if empty_control == "retained":
        _delete(workspace, "kept-private")
        _delete(workspace, "erased-private")
    result = _run(live, old, capsys, code=1)
    assert result["verdict"] == "INCONCLUSIVE"
    assert result["unguarded_exposed_subjects"] == (0 if empty_control == "target" else 2)


@pytest.mark.parametrize(
    ("mutation", "store", "field", "value"),
    [
        ("UPDATE projection SET revision = 'changed'", "projection", "retained_exact", 0),
        ("UPDATE records SET payload = 'wrong value'", "records", "retained_exact", 0),
        ("DELETE FROM managed_snapshot", "managed_snapshot", "retained_exact", 0),
        ("UPDATE projection SET record_id = 'new-key'", "projection", "retained_unexpected", 1),
        (
            "INSERT INTO records SELECT 'erased-private', record_id, payload, revision "
            "FROM records",
            "records",
            "guarded_target_rows",
            1,
        ),
        ("DELETE FROM tombstones", None, "ledger_mismatches", 1),
    ],
)
def test_rehearsal_detects_replay_regressions_and_stages_privately(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    mutation: str,
    store: str | None,
    field: str,
    value: int,
) -> None:
    live, old = tmp_path / "live.db", tmp_path / "old.db"
    workspace = _pair(live, old)
    _delete(workspace, "erased-private")
    replay = LocalErasureWorkspace.replay
    used = []

    def corrupt(staged: LocalErasureWorkspace) -> int:
        witness = staged._path
        used.append(witness)
        assert witness not in (live, old)
        assert stat.S_IMODE(witness.stat().st_mode) == 0o600
        assert stat.S_IMODE(witness.parent.stat().st_mode) == 0o700
        result = replay(staged)
        with closing(sqlite3.connect(witness)) as db, db:
            db.execute(mutation)
            if store is None:
                db.execute("DELETE FROM erasure_plans")
        return result

    monkeypatch.setattr(LocalErasureWorkspace, "replay", corrupt)
    result = _run(live, old, capsys, code=1)
    assert result["verdict"] == "FAIL"
    assert (result if store is None else result["stores"][store])[field] == value
    assert len(used) == 1 and not used[0].parent.exists()


def test_rehearsal_uses_committed_wal_and_one_version_of_each_input(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    live, old = tmp_path / "live.db", tmp_path / "old.db"
    workspace = _pair(live, old)
    replay = LocalErasureWorkspace.replay

    def race(staged: LocalErasureWorkspace) -> int:
        # Both sources change after capture. Neither change belongs to this result.
        _delete(workspace, "kept-private")
        with closing(sqlite3.connect(old)) as changed, changed:
            changed.execute("DELETE FROM managed_snapshot")
        return replay(staged)

    with closing(sqlite3.connect(live)) as reader:
        assert reader.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        reader.execute("BEGIN")
        assert reader.execute("SELECT count(*) FROM tombstones").fetchone() == (0,)
        _delete(workspace, "erased-private")
        monkeypatch.setattr(LocalErasureWorkspace, "replay", race)
        result = _run(live, old, capsys)
        assert result["tombstoned_subjects"] == 1
        assert result["stores"]["managed_snapshot"]["retained_exact"] == 1


def test_closed_wal_workspace_rehearses_without_creating_original_sidecars(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    live, old = tmp_path / "live.db", tmp_path / "old.db"
    workspace = _pair(live, old)
    _delete(workspace, "erased-private")
    with closing(sqlite3.connect(live)) as db:
        assert db.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
    files = {path: path.read_bytes() for path in tmp_path.iterdir()}
    assert set(files) == {live, old}
    assert _run(live, old, capsys)["verdict"] == "PASS"
    assert {path: path.read_bytes() for path in tmp_path.iterdir()} == files


def test_live_change_during_file_capture_refuses_the_rehearsal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    live, old = tmp_path / "live.db", tmp_path / "old.db"
    workspace = _pair(live, old)
    _delete(workspace, "erased-private")
    inspect = rehearsal._regular_file_stat
    calls = 0

    def race(path: Path) -> os.stat_result:
        nonlocal calls
        if path == live:
            calls += 1
            if calls == 2:
                workspace.put("new", "record", "unrelated concurrent write")
        return inspect(path)

    monkeypatch.setattr(rehearsal, "_regular_file_stat", race)
    assert main(["workspace", "--db", str(live), "rehearse", "--backup", str(old)]) == 2
    captured = capsys.readouterr()
    assert not captured.out and "changed during rehearsal capture" in captured.err


@pytest.mark.parametrize(
    "bad", ["alias", "symlink", "sidecar", "foreign", "corrupt", "ledger", "rollback"]
)
def test_rehearsal_refuses_invalid_inputs_without_sensitive_output(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], bad: str
) -> None:
    live, old = tmp_path / "sensitive-live.db", tmp_path / "sensitive-old.db"
    workspace = _pair(live, old)
    _delete(workspace, "erased-private")
    if bad == "alias":
        old.unlink()
        os.link(live, old)
    elif bad == "symlink":
        old.unlink()
        old.symlink_to(live)
    elif bad == "sidecar":
        Path(f"{old}-wal").touch()
    elif bad == "foreign":
        old.unlink()
        LocalErasureWorkspace.initialize(old)
    elif bad == "corrupt":
        old.write_bytes(b"not a SQLite backup")
    elif bad == "rollback":
        Path(f"{live}-journal").touch()
    else:
        with closing(sqlite3.connect(live)) as db, db:
            db.execute("DELETE FROM tombstones")
    before = [path.read_bytes() for path in (live, old)]
    assert main(["workspace", "--db", str(live), "rehearse", "--backup", str(old)]) == 2
    captured = capsys.readouterr()
    assert not captured.out
    assert "error:" in captured.err
    assert "sensitive" not in captured.err
    assert "private" not in captured.err
    assert [path.read_bytes() for path in (live, old)] == before
