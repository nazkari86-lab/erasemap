from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any, cast

import pytest

from erasemap import rehearsal
from erasemap.cli import main
from erasemap.workspace import LocalErasureWorkspace


def _inventory(path: Path, backups: list[dict[str, str]]) -> None:
    path.write_text(json.dumps({"backups": backups}), encoding="utf-8")


def _entry(path: Path, backup: Path, identifier: str) -> dict[str, str]:
    return {
        "id": identifier,
        "path": backup.name,
        "sha256": hashlib.sha256(backup.read_bytes()).hexdigest(),
    }


def _invoke(live: Path, manifest: Path, capsys: Any) -> dict[str, Any]:
    status = main(["workspace", "--db", str(live), "rehearse", "--inventory", str(manifest)])
    output = capsys.readouterr()
    assert not output.err
    return {"status": status, "report": cast(dict[str, Any], json.loads(output.out))}


def _workspace(tmp_path: Path) -> tuple[Path, Path]:
    live = tmp_path / "live.sqlite"
    backup = tmp_path / "before.sqlite"
    workspace = LocalErasureWorkspace.initialize(live)
    workspace.put("erased-private", "target", "private target")
    workspace.put("retained-private", "keep", "private retained")
    workspace.snapshot()
    workspace.backup(backup)
    plan = workspace.prepare("erased-private")
    workspace.approve(str(plan["plan_id"]), str(plan["plan_digest"]))
    workspace.execute(str(plan["plan_id"]))
    return live, backup


def test_inventory_rehearses_each_backup_against_one_ledger_and_sorts_ids(
    tmp_path: Path, capsys: Any
) -> None:
    live, backup = _workspace(tmp_path)
    second = tmp_path / "second.sqlite"
    second.write_bytes(backup.read_bytes())
    manifest = tmp_path / "inventory.json"
    _inventory(
        manifest,
        [_entry(tmp_path, second, "копия 2"), _entry(tmp_path, backup, "основная")],
    )

    result = _invoke(live, manifest, capsys)

    assert result["status"] == 0
    report = result["report"]
    assert report["verdict"] == "PASS"
    assert [item["id"] for item in report["backups"]] == ["копия 2", "основная"]
    assert [item["verdict"] for item in report["backups"]] == ["PASS", "PASS"]
    assert report["registered_backups"] == report["verified_backups"] == 2
    assert report["mismatched_backups"] == report["unverified_backups"] == 0
    assert "private" not in json.dumps(report)


def test_inventory_missing_entry_is_unverified_and_clean_entry_does_not_hide_it(
    tmp_path: Path, capsys: Any
) -> None:
    live, backup = _workspace(tmp_path)
    manifest = tmp_path / "inventory.json"
    entries = [
        _entry(tmp_path, backup, "present"),
        {"id": "missing", "path": "gone.db", "sha256": "0" * 64},
    ]
    _inventory(manifest, entries)

    result = _invoke(live, manifest, capsys)

    assert result["status"] == 1
    report = result["report"]
    assert report["verdict"] == "UNVERIFIED"
    assert [item["verdict"] for item in report["backups"]] == ["UNVERIFIED", "PASS"]
    assert report["verified_backups"] == 1
    assert report["unverified_backups"] == 1


def test_inventory_stale_hash_is_unverified_without_changing_inputs(
    tmp_path: Path, capsys: Any
) -> None:
    live, backup = _workspace(tmp_path)
    manifest = tmp_path / "inventory.json"
    before = (live.read_bytes(), backup.read_bytes())
    _inventory(manifest, [{"id": "stale", "path": backup.name, "sha256": "0" * 64}])

    result = _invoke(live, manifest, capsys)

    assert result["status"] == 1
    assert result["report"]["verdict"] == "UNVERIFIED"
    assert result["report"]["backups"][0]["reason"] == "digest_mismatch"
    assert (live.read_bytes(), backup.read_bytes()) == before


def test_inventory_rejects_duplicate_physical_backup_aliases(
    tmp_path: Path, capsys: Any
) -> None:
    live, backup = _workspace(tmp_path)
    alias = tmp_path / "alias.sqlite"
    alias.hardlink_to(backup)
    manifest = tmp_path / "inventory.json"
    entries = [_entry(tmp_path, backup, "first"), _entry(tmp_path, backup, "second")]
    entries[1]["path"] = alias.name
    _inventory(manifest, entries)

    result = _invoke(live, manifest, capsys)

    assert result["status"] == 1
    report = result["report"]
    assert report["verdict"] == "UNVERIFIED"
    assert all(item["verdict"] == "UNVERIFIED" for item in report["backups"])
    assert all(item["reason"] == "duplicate_file_alias" for item in report["backups"])


def test_inventory_observes_the_files_registered_before_ledger_capture(
    tmp_path: Path, capsys: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    live, first = _workspace(tmp_path)
    second = tmp_path / "second.sqlite"
    second.write_bytes(first.read_bytes())
    manifest = tmp_path / "roster.json"
    _inventory(manifest, [_entry(tmp_path, first, "first"), _entry(tmp_path, second, "second")])
    capture = rehearsal._capture_ledger

    def rotate_before_rehearsal(*args: Any) -> Any:
        result = capture(*args)
        replacement = tmp_path / "replacement.sqlite"
        replacement.write_bytes(second.read_bytes())
        replacement.replace(second)
        return result

    monkeypatch.setattr(rehearsal, "_capture_ledger", rotate_before_rehearsal)
    result = _invoke(live, manifest, capsys)
    assert result["report"]["verdict"] == "UNVERIFIED"
    assert [row["verdict"] for row in result["report"]["backups"]] == ["PASS", "UNVERIFIED"]


def test_inventory_actual_mismatch_takes_precedence_over_missing_coverage(
    tmp_path: Path, capsys: Any, monkeypatch: Any
) -> None:
    live, backup = _workspace(tmp_path)
    manifest = tmp_path / "inventory.json"
    _inventory(
        manifest,
        [
            _entry(tmp_path, backup, "observed"),
            {"id": "missing", "path": "gone.db", "sha256": "0" * 64},
        ],
    )
    replay = LocalErasureWorkspace.replay

    def corrupt(staged: LocalErasureWorkspace) -> int:
        result = replay(staged)
        with closing(sqlite3.connect(staged._path)) as db, db:
            db.execute("UPDATE projection SET payload = 'wrong'")
        return result

    monkeypatch.setattr(LocalErasureWorkspace, "replay", corrupt)
    result = _invoke(live, manifest, capsys)

    assert result["status"] == 1
    report = result["report"]
    assert report["verdict"] == "FAIL"
    assert report["mismatched_backups"] == 1
    assert report["unverified_backups"] == 1
    by_id = {item["id"]: item for item in report["backups"]}
    assert by_id["observed"]["verdict"] == "FAIL"
    assert by_id["missing"]["verdict"] == "UNVERIFIED"


def test_inventory_duplicate_ids_are_unverified_and_never_rehearsed(
    tmp_path: Path, capsys: Any
) -> None:
    live, backup = _workspace(tmp_path)
    manifest = tmp_path / "inventory.json"
    entry = _entry(tmp_path, backup, "same")
    second = dict(entry)
    second["path"] = "not-present.sqlite"
    _inventory(manifest, [entry, second])

    result = _invoke(live, manifest, capsys)

    assert result["status"] == 1
    report = result["report"]
    assert report["verdict"] == "UNVERIFIED"
    assert report["verified_backups"] == 0
    assert all(item["reason"] == "duplicate_id" for item in report["backups"])


def test_inventory_symlink_backup_is_unverified(tmp_path: Path, capsys: Any) -> None:
    live, backup = _workspace(tmp_path)
    link = tmp_path / "linked.sqlite"
    link.symlink_to(backup)
    manifest = tmp_path / "inventory.json"
    entry = _entry(tmp_path, backup, "linked")
    entry["path"] = link.name
    _inventory(manifest, [entry])

    result = _invoke(live, manifest, capsys)

    assert result["status"] == 1
    report = result["report"]
    assert report["verdict"] == "UNVERIFIED"
    assert report["backups"][0]["reason"] == "unreadable"


@pytest.mark.parametrize(
    "raw",
    [
        '{"backups":[],"backups":[{"id":"x","path":"b.sqlite","sha256":"' + "0" * 64 + '"}]}',
        '{"backups":[{"id":"x","id":"safe","path":"b.sqlite","sha256":"'
        + "0" * 64
        + '"}]}',
    ],
)
def test_inventory_rejects_duplicate_json_keys(
    tmp_path: Path, capsys: Any, raw: str
) -> None:
    live, _ = _workspace(tmp_path)
    manifest = tmp_path / "inventory.json"
    manifest.write_text(raw, encoding="utf-8")

    status = main(["workspace", "--db", str(live), "rehearse", "--inventory", str(manifest)])

    captured = capsys.readouterr()
    assert status == 2
    assert not captured.out
    assert "duplicate keys" in captured.err


def test_inventory_rejects_unsafe_operator_label_without_echoing_it(
    tmp_path: Path, capsys: Any
) -> None:
    live, backup = _workspace(tmp_path)
    manifest = tmp_path / "inventory.json"
    entry = _entry(tmp_path, backup, "invalid")
    entry["id"] = "../private\nlabel"
    _inventory(manifest, [entry])

    result = _invoke(live, manifest, capsys)

    assert result["status"] == 1
    report = result["report"]
    assert report["verdict"] == "UNVERIFIED"
    assert report["backups"][0]["reason"] == "invalid_id"
    assert "private" not in json.dumps(report)

