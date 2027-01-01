import json
import sqlite3
from contextlib import closing

import pytest

from scripts.pilot import run


def test_pilot_preserves_both_inputs(tmp_path):
    config = tmp_path / "stores.json"
    live = tmp_path / "live.db"
    old = tmp_path / "old.db"
    config.write_text(
        json.dumps(
            {
                "stores": [
                    dict(
                        name="source",
                        kind="sqlite",
                        path=live.name,
                        table="data",
                        subject_column="owner",
                    )
                ]
            }
        )
    )
    for p in [live, old]:
        with closing(sqlite3.connect(p)) as db, db:
            db.executescript("create table data(owner text);insert into data values ('b'),(null);")
            if p == old:
                db.execute("insert into data values ('a')")
    originals = live.read_bytes(), old.read_bytes()
    result = run(config, old, "a")
    assert result["result"] == "ARCHIVE_HAS_ROWS"
    assert result["working"]["before"] == 0
    assert result["archive"] == dict(before=1, after=0, others_unchanged=True, other_rows=2)
    assert originals == (live.read_bytes(), old.read_bytes())
    with pytest.raises(ValueError):
        run(config, live, "a")


def test_rehearsal_through_readonly_panel_preserves_inputs_and_controls(tmp_path):
    from threading import Thread

    from erasemap.live_stores import Store
    from erasemap.live_stores_cli import build_server
    from scripts.qdrant_container import call

    path = tmp_path / "working.sqlite"
    with closing(sqlite3.connect(path)) as db:
        db.executescript(
            "create table t(id integer primary key,owner text,x text);"
            "insert into t values (1,'private-id','secret'),(2,null,'keep'),(3,'b','keep');"
        )
        old = path.read_bytes()
        db.executescript("delete from t where id=1;")
    original = path.read_bytes()
    store = Store("one", "sqlite", str(path), "t", "owner", "", False, "Test", ("x",))
    server, url, token = build_server(stores=(store,))
    headers = {
        "Authorization": "Bearer " + token,
        "Origin": url,
        "X-EraSeMap-Store": "one",
        "X-EraSeMap-Subject": "private-id",
        "Content-Type": "application/octet-stream",
    }

    def trial(snapshot, expected=200):
        return call(
            url,
            "/api/sqlite-trial",
            method="POST",
            headers=headers,
            payload=snapshot,
            expected=expected,
        )

    with server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            result = trial(old)
            assert result["returned_count"] == 1
            assert result["working"]["before"] == result["working"]["after"] == 0
            assert result["archive"] == dict(before=1, after=0, others_unchanged=True, other_rows=2)
            assert not any(x in json.dumps(result) for x in ["private-id", "secret", "keep"])
            assert trial(original)["returned_count"] == 0
            assert trial(old[:-1], 400)["error"]
            with closing(sqlite3.connect(tmp_path / "unsafe.db")) as db:
                db.executescript(
                    "create table t(id integer primary key,owner text,x text);"
                    "insert into t values (1,'private-id','secret'),(2,'b','keep');"
                    "create trigger side_effect after delete on t begin delete from t; end;"
                )
            assert trial((tmp_path / "unsafe.db").read_bytes(), 400)["error"]
            headers["Origin"] = "https://example.org"
            assert trial(old, 403)["error"]
        finally:
            server.shutdown()
    assert path.read_bytes() == original


@pytest.mark.parametrize("target", ["live", "archive"])
@pytest.mark.parametrize(
    "operation",
    [
        "UPDATE data SET x='other' WHERE owner='b'",
        "SELECT RAISE(IGNORE)",
        "SELECT count(*) FROM data a, data b, data c",
    ],
)
def test_both_rehearsals_stop_before_triggers(tmp_path, operation, target):
    from io import BytesIO

    from erasemap.live_stores import StoreError, load_stores
    from erasemap.sqlite_rehearsal import rehearse_upload

    paths = {key: tmp_path / f"{key}.db" for key in ("live", "archive")}
    for key, path in paths.items():
        with closing(sqlite3.connect(path)) as db:
            db.executescript(
                "CREATE TABLE data(id INTEGER PRIMARY KEY, owner TEXT, x TEXT);"
                "INSERT INTO data VALUES(1,'a','a'),(2,'b','b');"
            )
            if key == target:
                when = "BEFORE" if "RAISE" in operation else "AFTER"
                db.executescript(f"CREATE TRIGGER t {when} DELETE ON data BEGIN {operation}; END;")
    config = tmp_path / "stores.json"
    config.write_text(
        json.dumps(
            {
                "stores": [
                    dict(
                        name="users",
                        kind="sqlite",
                        path="live.db",
                        table="data",
                        subject_column="owner",
                    )
                ]
            }
        )
    )
    original = {k: p.read_bytes() for k, p in paths.items()}
    with pytest.raises(StoreError, match="триггерами"):
        run(config, paths["archive"], "a")
    with pytest.raises(StoreError, match="триггерами"):
        rehearse_upload(load_stores(config)[0], "a", BytesIO(original["archive"]))
    assert original == {k: p.read_bytes() for k, p in paths.items()}
