import json
import sqlite3
from contextlib import closing

import pytest

from erasemap.cli import main
from erasemap.inventory import check


def test_inventory(tmp_path, capsys):
    folder = tmp_path / "backups"
    folder.mkdir()
    path = folder / "working"
    with closing(sqlite3.connect(path)) as db:
        db.executescript(
            "create table events(owner, value); insert into events values('Person','PRIVATE_DATA');"
        )
    config = tmp_path / "stores.json"
    config.write_text(
        json.dumps(
            dict(
                stores=[
                    dict(
                        name="events",
                        kind="sqlite",
                        path="backups/working",
                        table="events",
                        subject_column="owner",
                    )
                ]
            )
        )
    )
    args = ["inventory", str(folder), "--config", str(config)]
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out)["tables_checked"] == 1
    original = config.read_text()
    options = json.loads(original)
    options["stores"][0]["preview_columns"] = ["missing"]
    config.write_text(json.dumps(options))
    assert check(folder, config)["issues"][0]["reason"] == "MISSING_COLUMN"
    config.write_text(original)
    data = path.read_bytes()
    copy = folder / "nested" / "archive.123"
    copy.parent.mkdir()
    copy.write_bytes(data)
    (folder / "broken.db").write_bytes(b"not sqlite")
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE unknown(secret)")
    assert main(args) == 3
    output = capsys.readouterr().out
    assert "PRIVATE_DATA" not in output and "Person" not in output and str(folder) not in output
    assert {r["reason"] for r in json.loads(output)["issues"]} == {
        "UNREGISTERED_FILE",
        "UNREGISTERED_OBJECT",
        "UNKNOWN_FORMAT",
    }
    assert copy.read_bytes() == data
    path.unlink()
    assert check(folder, config)["status"] == "REVIEW_REQUIRED"
    with pytest.raises(ValueError):
        check(copy.parent, config)


def test_links_and_stale_schema(tmp_path):
    file = tmp_path / "only.db"
    with closing(sqlite3.connect(file)) as db:
        db.execute("create table events(id)")
    p = tmp_path / "config.json"
    p.write_text(
        json.dumps(
            dict(
                stores=[
                    dict(
                        name="events",
                        kind="sqlite",
                        path="only.db",
                        table="events",
                        subject_column="owner",
                    )
                ]
            )
        )
    )
    assert check(tmp_path, p)["issues"][0]["reason"] == "MISSING_COLUMN"
    (tmp_path / "stale").symlink_to(file)
    assert "SKIPPED_LINK_OR_SPECIAL" in {r["reason"] for r in check(tmp_path, p)["issues"]}
    (tmp_path / "only.db-wal").write_bytes(b"")
    assert "NOT_STANDALONE" in {r["reason"] for r in check(tmp_path, p)["issues"]}
