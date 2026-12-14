"""End-to-end local requests against real dashboard sessions and temporary records."""

from __future__ import annotations

import io
import json
import sqlite3
import sys
from contextlib import closing, contextmanager
from hashlib import sha256
from pathlib import Path
from queue import Queue
from threading import Thread
from typing import Any
from urllib.parse import urlsplit

import pytest

from erasemap import live_stores_cli as live
from erasemap.cli import main
from erasemap.live_recovery_demo import ARCHIVES
from scripts.verify_qdrant_recovery import call


@pytest.fixture
def source(tmp_path: Path) -> Path:
    manifest = {}
    settings = []
    for name, filename in ARCHIVES.items():
        db = tmp_path / filename
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute(
                "CREATE TABLE population(id INTEGER PRIMARY KEY,"
                "country_code TEXT,year INT,population INT)"
            )
            conn.executemany(
                "INSERT INTO population(country_code,year,population) VALUES (?,?,?)",
                [
                    (code, year, 1000000 + (year - 2000) * slope)
                    for code, slope in [("KAZ", 35000), ("UZB", 5000), ("KGZ", 6000)]
                    for year in range(2000, 2025)
                ],
            )
        manifest[name] = sha256(db.read_bytes()).hexdigest()
        settings.append(
            dict(
                name=name,
                kind="sqlite",
                path=filename,
                table="population",
                subject_column="country_code",
                allow_delete=True,
                preview_columns=["year", "population"],
            )
        )
    (tmp_path / "archives.json").write_text(json.dumps(manifest))
    config = tmp_path / "stores.json"
    config.write_text(json.dumps({"stores": settings}))
    return config


@contextmanager
def session(
    monkeypatch: pytest.MonkeyPatch, source: Path, *, demo: bool = False, kit: bool = False
):
    ready: Queue[Any] = Queue()
    serve = live.serve_dashboard

    def record(*args, **kwargs):
        result = serve(*args, **kwargs)
        ready.put(result)
        return result

    monkeypatch.setattr(live, "serve_dashboard", record)
    args = ["live", "--config", str(source), "dashboard", "--enable-delete"]
    if demo:
        args.extend(["--population-demo", "--demo-archives", str(source.parent)])
    if kit:
        args.extend(["--comparison-kit", str(Path.cwd())])
    status = []
    thread = Thread(target=lambda: status.append(main(args)), daemon=True)
    thread.start()
    server, origin, token = ready.get(timeout=5)
    assert urlsplit(origin).hostname == "127.0.0.1"

    def api(verb, expected=200, headers=None, data=None, **body):
        return call(
            origin,
            "/api/" + verb,
            method="POST",
            expected=expected,
            payload=body if data is None else data,
            headers={"Origin": origin, "Authorization": "Bearer " + token, **(headers or {})},
        )

    try:
        yield api, origin
    finally:
        server.shutdown()
        thread.join(8)
        assert status == [0]


def test_recovery_experiments_and_unchanged_archives(monkeypatch, source):
    copies = {f: (source.parent / f).read_bytes() for f in ARCHIVES.values()}
    with session(monkeypatch, source, demo=True) as (api, origin):
        assert b"continuation.js" in call(origin, "/")
        assert b"har-save" in call(origin, "/continuation.js")
        assert b"postMessage" in call(origin, "/onnx-worker.js")
        args = {"subject": "KAZ"}
        assert api("inspect", **args)["status"] == "PRESENT"
        assert len(api("preview", store="world_bank", **args)["rows"]) == 25
        api("recover", 409, scenario="ordinary", **args)
        plan = api("prepare", **args)["plan_digest"]
        api("delete", 409, digest=plan, confirmation="KGZ", **args)
        api(
            "delete",
            403,
            digest=plan,
            confirmation="KAZ",
            headers={"Origin": "https://invalid.example"},
            **args,
        )
        assert (
            api("delete", digest=plan, confirmation="KAZ", **args)["after"]["status"]
            == "ABSENT_IN_REGISTERED_STORES"
        )
        assert api("inspect", **args)["recovery_ready"]
        assert api("recover", scenario="normal", **args)["status"] == "PASS"
        assert api("recover", scenario="missing", **args)["verified"] == 1
        assert api("vector", **args)["after"]["target_points"] == 0
        assert api("learning", **args)["after"]["target_training_rows"] == 0
        assert api("model-checkpoint-demo", **args)["returned"]
        api("vector", 409, subject="no-such-id")
        assert api("model", scenario="all")["minimum_cost"] == 4
        assert not api("signed", scenario="all")["live_available_during_restore"]
        assert len(api("recovery-comparison")["trials"]) == 4
        api("discovery", 409, budget="31", family="all", objective="class")
        assert api("discovery", budget="3", family="all", objective="class")
        api("reset", 409, confirmation="wrong")
        assert api("reset", confirmation="reset")["reset"]
        assert not api("inspect", **args)["recovery_ready"]
        assert all((source.parent / f).read_bytes() == data for f, data in copies.items())
        bad = source.parent / ARCHIVES["world_bank"]
        bad.write_bytes(b"invalid checksum")
        api("reset", 409, confirmation="reset")
        api("learning", 409, **args)
        assert api("inspect", **args)["status"] == "PRESENT"


def test_continuation_and_upload_boundaries(monkeypatch, source):
    with session(monkeypatch, source) as (api, _):
        args = dict(start="1", length="1")
        api("continuation", 403, headers={"Origin": "https://invalid.example"}, **args)
        api("continuation", 409, start="30", length="1")
        api("continuation", 400, start=1, length="1")
        api("continuation-vector", 404, **args)
        assert api("continuation", **args)["comparisons"]["old"]["next_changed_labels"] == 50
        assert len(api("sqlite-copy-options")["stores"]) == 2
        original = (source.parent / ARCHIVES["world_bank"]).read_bytes()
        args = dict(subject="KAZ")
        api("delete", digest=api("prepare", **args)["plan_digest"], confirmation="KAZ", **args)
        assert api("inspect", **args)["status"] == "ABSENT_IN_REGISTERED_STORES"
        api("sqlite-copy", 415)
        headers = {"Content-Type": "application/octet-stream"}
        api("sqlite-copy", 400, headers=headers, data=original)
        headers["X-EraSeMap-Subject"] = "KAZ"
        api("audit-restore-qdrant", 409, headers=headers, data=b"no connection")
        api("sqlite-copy", 400, headers=headers, data=original)
        headers["X-EraSeMap-Store"] = "none"
        api("sqlite-copy", 409, headers=headers, data=original)
        headers["X-EraSeMap-Store"] = "world_bank"
        api("sqlite-copy", 400, headers=headers, data=b"")
        result = api("sqlite-copy", headers=headers, data=original)
        assert result["working_count"] == 0 and result["copy_count"] == 25
        assert api("inspect", **args)["status"] == "ABSENT_IN_REGISTERED_STORES"
        assert not api("audit-options")["restore_model"]
        api("audit-restore-model", 409, subject="KAZ", checkpoint="one")
        assert api("audit-qdrant", subject="KAZ")["live"]["status"] == "UNVERIFIED"
        tests = [
            dict(name=role, role=role, input=str(value), rule="at_least", value="1,0")
            for role, value in (("subject", 1), ("control", 2))
        ]
        for invalid in [[], tests[:1], tests * 2, [tests[0], {}]]:
            api(
                "audit-probe-set",
                409,
                subject="KAZ",
                input_type="scalar",
                tests=json.dumps(invalid),
            )
        assert api("audit-probe-set", subject="KAZ", input_type="scalar", tests=json.dumps(tests))[
            "saved"
        ]
        assert api("audit-model", subject="KAZ")["live"]["status"] == "UNVERIFIED"


def test_offline_routes_fail_closed_on_unverified_artifacts(monkeypatch, source):
    import subprocess

    # Never start a container in the unit suite. Missing or malformed results fail closed.
    def fake(cmd, **kwargs):
        assert kwargs["cwd"] == Path.cwd() and kwargs["timeout"] == 300
        return subprocess.CompletedProcess(cmd, 1, b"", b"Docker")

    monkeypatch.setattr(live.subprocess, "run", fake)
    with session(monkeypatch, source, demo=True, kit=True) as (api, _):
        for route in ["full-recovery-comparison", "qdrant-rehearsal"]:
            assert "Docker" in api(route, 409)["error"]
        args = dict(start="1", length="1")
        assert "Docker" in api("continuation-vector", 409, **args)["error"]

        def missing(cmd, **kwargs):
            Path(cmd[cmd.index("--output") + 1]).write_text("{}")
            return subprocess.CompletedProcess(cmd, 0, b"", b"")

        monkeypatch.setattr(live.subprocess, "run", missing)
        api("continuation-vector", 409, **args)
        api("qdrant-rehearsal", 409)

        def timeout(cmd, **kwargs):
            raise subprocess.TimeoutExpired(cmd, 300)

        monkeypatch.setattr(live.subprocess, "run", timeout)
        api("continuation-vector", 409, **args)
        api("qdrant-rehearsal", 409)
        assert api("inspect", subject="KAZ")["status"] == "PRESENT"


def test_cli_confirm_and_reject(monkeypatch, source, capsys):
    class Terminal(io.StringIO):
        def isatty(self):
            return True

    args = ["live", "--config", str(source)]
    assert main(["live", "prepare", "KAZ"]) == 2
    assert main([*args, "dashboard", "--port", "65536"]) == 2
    assert main([*args, "dashboard", "--demo-archives", str(source.parent)]) == 2
    assert main([*args, "dashboard", "--comparison-kit", str(source.parent)]) == 2
    assert main([*args, "prepare", "KAZ"]) == 0
    digest = json.loads(capsys.readouterr().out)["plan_digest"]
    execute = [*args, "execute", "KAZ", "--plan", digest]
    monkeypatch.setattr(sys, "stdin", io.StringIO("DELETE KAZ\n"))
    assert main(execute) == 2
    monkeypatch.setattr(sys, "stdin", Terminal("DELETE OTHER\nDELETE KAZ\n"))
    assert main(execute) == 2
    assert main(execute) == 0
    assert main(execute) == 2
    assert main([*args, "inspect", "KAZ"]) == 0
