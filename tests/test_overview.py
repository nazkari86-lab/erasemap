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


def test_summary_degrades_per_source_without_exposing_inputs(tmp_path, monkeypatch):
    path = tmp_path / "private.db"
    with closing(sqlite3.connect(path)) as db:
        db.executescript(
            "CREATE TABLE t(id INTEGER PRIMARY KEY,user TEXT,x TEXT);"
            "INSERT INTO t VALUES(42,'private-id','private-value');"
        )
        old = path.read_bytes()
        db.executescript("ALTER TABLE t ADD COLUMN missing TEXT; UPDATE t SET x='new';")
    store = Store("one", "sqlite", str(path), "t", "user", "", False, "Name", ("x", "missing"))
    missing = Store("two", "sqlite", str(tmp_path / "missing"), "t", "user", "", False)
    panel = AuditPanel(None)
    args = (store, missing), panel, "private-id", panel.revision
    result = overview(*args, ("one", io.BytesIO(b"private-invalid")))
    assert result["issues"] == ["LIVE_SIGNAL", "INCOMPLETE"]
    first, second = result["observations"]
    assert first["live"] == 1 and first["reason"] == "sqlite_copy_unverified"
    assert first["returned"] is None and second["reason"] == "working_unverified"
    assert "private" not in json.dumps(result)
    partial = overview(*args, ("one", io.BytesIO(old)))
    assert partial["issues"] == ["LIVE_SIGNAL", "CHANGED", "INCOMPLETE"]
    row = partial["observations"][0]
    assert row["reason"] == "sqlite_fields_partial" and row["changed"] == 1
    assert "private" not in json.dumps(partial)
    monkeypatch.setattr("erasemap.overview.inspect", lambda *_: {"stores": [{"count": 0}]})
    row = overview(*args, ("one", io.BytesIO(old)))["observations"][0]
    assert row["reason"] == "working_changed"
    assert row["live"] is row["returned"] is None and row["residual"]


@pytest.mark.parametrize("seen", [0, 1])
def test_partial_external_results_are_not_reported_as_exact(seen):
    class Panel:
        audit = type("Targets", (), {"qdrant": True, "model": True})
        revision = "revision"

        def compare(self, subject, kind):
            if kind == "model":
                raise StoreError("private problem")
            return {
                "assessment": {
                    "status": "PARTIAL_RETURN_DETECTED" if seen else "UNVERIFIED",
                    "reason": "copy_inventory_partial",
                },
                "live": {"status": "NOT_DETECTED", "count": 0},
                "restored": {"status": "PRESENT", "count": 12},
                "returned_count": seen,
                "returned": bool(seen),
            }

    result = overview((), Panel(), "private-id", "revision")
    row, model = result["observations"]
    assert not row["complete"] and not model["complete"]
    assert model["reason"] == "comparison_unavailable"
    assert (row["returned"], row.get("lower_bound")) == ((1, True) if seen else (None, None))
    assert ("COPY_SIGNAL" in result["issues"]) == bool(seen)
    assert "private" not in json.dumps(result)


def test_summary_compares_two_local_model_endpoints_without_exporting_probes():
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Model(BaseHTTPRequestHandler):
        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert data == {"inputs": ["private-probe", "private-control"]}
            answers = {
                "/live": ["x", "ok"],
                "/old": ["private-output", "ok"],
                "/bad": ["private-output", "incorrect"],
            }
            body = json.dumps(
                {"model_version": self.path, "predictions": answers[self.path]}
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with ThreadingHTTPServer(("127.0.0.1", 0), Model) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        prefix = f"http://127.0.0.1:{server.server_port}"
        try:
            for endpoint, issues in [
                ("/old", ["COPY_SIGNAL", "CHANGED"]),
                ("/bad", ["INCOMPLETE"]),
            ]:
                panel = AuditPanel(None)
                panel.connect_model(
                    dict(
                        live_url=prefix + "/live",
                        live_key="",
                        copy_url=prefix + endpoint,
                        copy_key="",
                        restore_url="",
                        restore_key="",
                    )
                )
                panel.save_probes(
                    dict(
                        subject="private-id",
                        input_type="text",
                        target="private-probe",
                        target_rule="equals",
                        target_value="private-output",
                        control="private-control",
                        control_rule="equals",
                        control_value="ok",
                    )
                )
                result = overview((), panel, "private-id", panel.revision)
                assert result["issues"] == issues
                assert "private" not in json.dumps(result)
                if endpoint == "/bad":
                    assert result["observations"][0]["returned"] is None
                    assert result["observations"][0]["reason"] == "control_failed"
        finally:
            server.shutdown()
