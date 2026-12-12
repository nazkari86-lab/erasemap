from __future__ import annotations

import hashlib
import io
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from shutil import copyfile
from typing import Any

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from erasemap.cli import main


class TerminalInput(io.StringIO):
    def isatty(self) -> bool:
        return True


def test_workspace_cli_requires_local_confirmation_of_subject(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    database = tmp_path / "workspace.sqlite3"

    def run(*args: str, expected_code: int = 0) -> dict[str, Any]:
        assert main(["workspace", "--db", str(database), *args]) == expected_code
        output = capsys.readouterr().out
        return json.loads(output) if output else {}

    assert run("demo")["subject_id"] == "demo-subject"
    assert run("inspect", "demo-retained")["counts"]["records"] == 1
    plan_id = run("prepare", "demo-subject")["plan_id"]
    assert run("verify", plan_id, expected_code=1)["verdict"] != "COMPLETE_WITHIN_ENVELOPE"
    assert not run("execute", plan_id, expected_code=2)

    monkeypatch.setattr("sys.stdin", io.StringIO("DELETE demo-subject\n"))
    assert not run("approve", plan_id, expected_code=2)
    monkeypatch.setattr("sys.stdin", TerminalInput("DELETE demo-retained\n"))
    assert not run("approve", plan_id, expected_code=2)
    assert run("inspect", "demo-subject")["counts"]["records"] == 2

    monkeypatch.setattr("sys.stdin", TerminalInput("DELETE demo-subject\n"))
    run("approve", plan_id)
    run("execute", plan_id)
    run("replay")
    observed = run("verify", plan_id)
    assert observed["verdict"] == "COMPLETE_WITHIN_ENVELOPE"
    assert observed["counts"] == {"records": 0, "projection": 0, "managed_snapshot": 0}
    assert run("inspect", "demo-retained")["counts"]["records"] == 1

    config = run("mcp-config")["mcpServers"]["erasemap"]
    assert config["type"] == "stdio"
    assert config["args"][-3:] == ["--db", str(database.resolve()), "serve"]


def test_full_backup_restores_only_retained_records_via_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    current = tmp_path / "live.sqlite3"
    backup = tmp_path / "backup.sqlite3"
    recovered = tmp_path / "recovered.sqlite3"

    def run(database: Path, *args: str, code: int = 0) -> dict[str, Any]:
        assert main(["workspace", "--db", str(database), *args]) == code
        output = capsys.readouterr().out
        return json.loads(output) if output else {}

    run(current, "demo")
    assert run(current, "backup", "--output", str(backup))["backed_up"]
    plan_id = run(current, "prepare", "demo-subject")["plan_id"]
    monkeypatch.setattr("sys.stdin", TerminalInput("DELETE demo-subject\n"))
    run(current, "approve", plan_id)
    run(current, "execute", plan_id)

    assert run(current, "restore", "--backup", str(backup), "--output", str(recovered))["restored"]
    run(recovered, "replay")
    assert run(recovered, "verify", plan_id)["verdict"] == "COMPLETE_WITHIN_ENVELOPE"
    assert run(recovered, "inspect", "demo-retained")["counts"]["records"] == 1
    assert not run(current, "restore", "--backup", str(backup), "--output", str(recovered), code=2)


def test_cli_recovers_offline_and_refuses_older_signed_checkpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    live = tmp_path / "live.sqlite3"
    backup = tmp_path / "backup.sqlite3"
    recovered = tmp_path / "recovered.sqlite3"
    older = tmp_path / "older.json"
    current = tmp_path / "current.json"
    private_path = tmp_path / "private.pem"
    public_path = tmp_path / "public.pem"
    key = Ed25519PrivateKey.generate()
    private_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    public_path.write_bytes(
        key.public_key().public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
    )

    def run(database: Path | None, *args: str, code: int = 0) -> dict[str, Any]:
        db_args = ["--db", str(database)] if database is not None else []
        assert main(["workspace", *db_args, *args]) == code
        output = capsys.readouterr().out
        return json.loads(output) if output else {}

    run(live, "demo")
    run(live, "backup", "--output", str(backup))
    old = run(live, "journal-export", "--private-key", str(private_path), "--output", str(older))
    plan_id = run(live, "prepare", "demo-subject")["plan_id"]
    monkeypatch.setattr("sys.stdin", TerminalInput("DELETE demo-subject\n"))
    run(live, "approve", plan_id)
    run(live, "execute", plan_id)
    exported = run(
        live,
        "journal-export",
        "--private-key",
        str(private_path),
        "--output",
        str(current),
        "--backup",
        str(backup),
    )
    assert old["journal_sha256"] != exported["journal_sha256"]
    original = current.read_bytes()
    assert not run(
        live, "journal-export", "--private-key", str(private_path), "--output", str(current), code=2
    )
    assert current.read_bytes() == original
    live.rename(tmp_path / "unavailable.sqlite3")
    private_path.rename(tmp_path / "offline-private.pem")

    def recover(
        journal: Path,
        *,
        code: int,
        source: Path = backup,
        checkpoint: str = exported["journal_sha256"],
    ) -> dict[str, Any]:
        return run(
            None,
            "restore",
            "--backup",
            str(source),
            "--output",
            str(recovered),
            "--journal",
            str(journal),
            "--public-key",
            str(public_path),
            "--expected-journal-sha256",
            checkpoint,
            "--require-backup-binding",
            code=code,
        )

    assert not recover(older, code=2)
    assert not recover(older, code=2, checkpoint=old["journal_sha256"])
    changed = tmp_path / "changed.sqlite3"
    copyfile(backup, changed)
    with closing(sqlite3.connect(changed)) as handle, handle:
        handle.execute(
            "UPDATE records SET payload = ? WHERE subject_id = ?",
            ("changed retained record", "demo-retained"),
        )
    assert not recover(current, source=changed, code=2)
    assert not recovered.exists()
    result = recover(current, code=0)
    assert result["restored"]
    assert (
        result["verified_backup_sha256"]
        == "sha256:" + hashlib.sha256(backup.read_bytes()).hexdigest()
    )
    run(recovered, "replay")
    proof = run(recovered, "verify", plan_id)
    assert proof["verdict"] == "COMPLETE_WITHIN_ENVELOPE"
    assert all(value == 0 for value in proof["counts"].values())
    assert run(recovered, "inspect", "demo-retained")["counts"]["records"] == 1
