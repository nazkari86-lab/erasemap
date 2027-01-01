from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from erasemap.cli import main
from erasemap.live_stores import StoreError, execute, inspect, load_stores, prepare


def configured(tmp_path: Path, *, enabled: bool = False) -> Path:
    config = tmp_path / "stores.json"
    config.write_text(
        json.dumps(
            {
                "stores": [
                    {
                        "name": "users",
                        "kind": "sqlite",
                        "path": "users.sqlite",
                        "table": "users",
                        "subject_column": "id",
                        "allow_delete": enabled,
                    }
                ]
            }
        )
    )
    return config


def test_live_inspect_does_not_create_database_and_uses_exact_subject(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = configured(tmp_path)
    db = tmp_path / "users.sqlite"
    assert main(["live", "--config", str(config), "inspect", "10"]) == 1
    assert json.loads(capsys.readouterr().out)["status"] == "UNVERIFIED"
    assert not db.exists()
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("CREATE TABLE users (id TEXT COLLATE NOCASE, data TEXT)")
        conn.execute("INSERT INTO users VALUES ('Alice', 'private content')")
    assert main(["live", "--config", str(config), "inspect", "alice"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["stores"][0]["count"] == 0
    assert inspect(load_stores(config), "Alice")["stores"][0]["count"] == 1


def test_live_stale_plan_and_cascading_delete_preserve_rows(tmp_path: Path) -> None:
    config = configured(tmp_path, enabled=True)
    db = tmp_path / "users.sqlite"
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("CREATE TABLE users (id TEXT PRIMARY KEY)")
        conn.execute("CREATE TABLE history (id TEXT REFERENCES users(id) ON DELETE CASCADE)")
        conn.execute("INSERT INTO users VALUES ('target')")
    stores = load_stores(config)
    observed = prepare(stores, "target")
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("INSERT INTO history VALUES ('target')")
    rejected = execute(stores, "target", observed["plan_digest"])
    assert "error" in rejected["changes"][0]
    assert rejected["after"]["status"] == "PRESENT"
    with closing(sqlite3.connect(db)) as conn, conn:
        assert conn.execute("SELECT count(*) FROM history").fetchone() == (1,)
        conn.execute("DELETE FROM history")
        conn.execute("DELETE FROM users")
    with pytest.raises(StoreError, match="Plan changed"):
        execute(stores, "target", observed["plan_digest"])


def test_prepare_fails_if_any_source_is_unavailable(tmp_path, capsys):
    config = configured(tmp_path, enabled=True)
    args = ["live", "--config", str(config), "prepare", "10"]
    assert main(args) == 1
    assert json.loads(capsys.readouterr().out)["unavailable_stores"] == 1
    assert not (tmp_path / "users.sqlite").exists()
    with closing(sqlite3.connect(tmp_path / "users.sqlite")) as db:
        db.executescript("CREATE TABLE users(id TEXT); INSERT INTO users VALUES('10');")
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "PRESENT"


def test_sqlite_version_requirement_is_reported(tmp_path, monkeypatch):
    config = configured(tmp_path)
    with closing(sqlite3.connect(tmp_path / "users.sqlite")) as db:
        db.execute("CREATE TABLE users(id TEXT)")
    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 36, 0))
    report = inspect(load_stores(config), "A12")
    assert report["status"] == "UNVERIFIED"
    assert "3.37" in report["stores"][0]["error"]
