import io
import json
import sqlite3
import time
from contextlib import closing
from threading import Thread

import pytest

from erasemap.live_audit_panel import AuditPanel
from erasemap.live_stores import Store, StoreError
from erasemap.live_stores_cli import build_server
from erasemap.overview import overview
from scripts.qdrant_container import call


def test_copy_and_scope(tmp_path):
    path = tmp_path / "db"
    with closing(sqlite3.connect(path)) as db:
        db.executescript(
            "create table t(id INTEGER PRIMARY KEY,user TEXT,x TEXT);"
            "insert into t values(2,'private-id','private-content');"
        )
        old = path.read_bytes()
        db.execute("delete from t")
        db.commit()
    stores = (Store("one", "sqlite", str(path), "t", "user", "", False, "Name", ("x",)),)
    panel = AuditPanel(None)
    args = stores, panel, "private-id", panel.revision
    assert overview(*args)["issues"] == ["INCOMPLETE"]
    result = overview(*args, ("one", io.BytesIO(old)))
    assert result["issues"] == ["COPY_SIGNAL"]
    assert "private" not in json.dumps(result)
    assert overview(*args, ("one", io.BytesIO(path.read_bytes())))["status"] == "NO_SIGNAL_IN_SCOPE"
    with pytest.raises(StoreError):
        overview(*args[:3], "stale")
    with pytest.raises(StoreError):
        overview((), *args[1:])


def test_expire_and_reset():
    server, url, token = build_server(idle_seconds=0.15)
    with server:
        Thread(target=server.serve_forever, daemon=True).start()

        def post(k, args=None, code=200):
            return call(
                url,
                "/api/" + k,
                method="POST",
                payload=args or {},
                headers={"Authorization": "Bearer " + token, "Origin": url},
                expected=code,
            )

        try:
            data = dict(
                live_url="http://127.0.0.1:1234/live",
                copy_url="http://127.0.0.1:1234/copy",
                live_key="secret",
                copy_key="",
                restore_key="",
                restore_url="",
            )
            for choice in ["expire", "reset"]:
                r = post("audit-connect-model", data)
                assert r["model"]
                if choice == "expire":
                    time.sleep(0.35)
                else:
                    post("forget")
                assert not post("options")["model"]
                post("summary", dict(subject="X", revision=r["revision"]), 400)
        finally:
            server.shutdown()
