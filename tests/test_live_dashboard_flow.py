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
    args = [
        "live",
        "--config",
        str(source),
        "dashboard",
        "--enable-delete",
        "--reader-ledger",
        str(source.parent / "ledger.db"),
    ]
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


def test_stream_boundary_and_retry(monkeypatch, source):
    settings = dict(dataset="emg", seed="17", start="0")
    with session(monkeypatch, source) as (api, origin):
        assert b"stream-timeline" in call(origin, "/stream.js")
        request = dict(dataset="har", start="1", first="example", second="")
        api("missing", 403, headers={"Origin": "https://invalid.example"}, **request)
        api("missing", 409, **{**request, "start": "9"})
        api("missing", 409, **{**request, "first": "x"})
        assert b"isolated-replay" in call(origin, "/missing.js")
        monkeypatch.setattr(live, "panel_trial", lambda *args: {"args": list(args)})
        assert api("missing", **request)["args"] == ["har", 1, "example", ""]
        pair = dict(**settings, source="1", target="5")
        api("restricted", 403, headers={"Origin": "https://invalid.example"}, **pair)
        api("restricted", 400, **settings)
        api("restricted", 400, **{**pair, "target": True})
        api("restricted", 409, **{**pair, "source": "5"})
        api("restricted", 409, **{**pair, "target": "6"})
        monkeypatch.setattr(live, "timed_case", lambda *args: {"pair": list(args)})
        assert api("restricted", **pair)["pair"] == ["emg", 17, 0, 1, 5]
        api("catchup", 403, headers={"Origin": "https://invalid.example"}, **settings)
        api("catchup", 409, **{**settings, "dataset": "third"})
        api("catchup", 400, **{**settings, "start": True})
        monkeypatch.setattr(live, "run_catchup", lambda *args: {"case": list(args)})
        assert api("catchup", **settings)["case"] == ["emg", 17, 0]
        api("resilience", 403, headers={"Origin": "https://invalid.example"}, **settings)
        api("resilience", 409, **{**settings, "start": "-1"})
        api("resilience", 400, **{**settings, "seed": 17})
        monkeypatch.setattr(live, "run_resilience", lambda *args: {"plan": list(args)})
        assert api("resilience", **settings)["plan"] == ["emg", 17, 0]
        api("stream", 403, headers={"Origin": "https://invalid.example"}, **settings)
        api("stream", 400, **{**settings, "seed": True})
        for key, value in (("dataset", "other"), ("seed", "1"), ("start", "8")):
            api("stream", 409, **{**settings, key: value})

        def unavailable(*args):
            raise ValueError("private detail")

        monkeypatch.setattr(live, "run_stream", unavailable)
        assert "private detail" not in api("stream", 409, **settings)["error"]
        monkeypatch.setattr(live, "run_stream", lambda *args: {"input": list(args)})
        assert api("stream", **settings)["input"] == ["emg", 17, 0]


def test_continuation_and_upload_boundaries(monkeypatch, source):
    with session(monkeypatch, source) as (api, _):
        args = dict(start="1", length="1")
        api("continuation", 403, headers={"Origin": "https://invalid.example"}, **args)
        api("continuation", 409, start="30", length="1")
        api("continuation", 400, start=1, length="1")
        api("continuation-vector", 404, **args)
        settings = dict(start="1", length="1", seed="17", budget="8", damage="no", vector="no")
        api("training", 403, headers={"Origin": "https://invalid.example"}, **settings)
        for field, value in (
            ("seed", "3"),
            ("budget", "17"),
            ("damage", "invalid"),
            ("vector", "yes"),
        ):
            api("training", 409, **{**settings, field: value})
        network = api("training", **settings)["neural"]
        assert network["passed"] and network["results"]["stale"]["after"] == 8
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


@pytest.mark.parametrize("failure", ["qdrant", "model", "both", "neither"])
def test_combined_restore_keeps_partial_reports_and_declines_stale_request(
    monkeypatch, source, failure
):
    from erasemap.live_audit_panel import AuditPanel
    from erasemap.live_external_audit import ExternalAudit
    from erasemap.live_stores import StoreError

    calls = []

    def snapshot(self, subject, reader, size):
        assert reader.read() == b"old" and size == 3
        calls.append(("qdrant", subject))
        if failure in {"qdrant", "both"}:
            raise StoreError("Snapshot failed")
        return {"subject": subject}

    def model(self, subject, checkpoint):
        assert checkpoint == "v1"
        calls.append(("model", subject))
        if failure in {"model", "both"}:
            raise RuntimeError("private remote exception")
        return {"subject": subject}

    monkeypatch.setattr(ExternalAudit, "check_qdrant_schema", lambda *_: None)
    monkeypatch.setattr(AuditPanel, "restore_qdrant", snapshot)
    monkeypatch.setattr(AuditPanel, "restore_model", model)
    with session(monkeypatch, source) as (api, _):
        api(
            "audit-connect-qdrant", url="http://127.0.0.1:6333", collection="live", key="",
            field="owner", subject_type="integer", restored="",
        )
        options = api(
            "audit-connect-model", live_url="http://127.0.0.1:8001/predict",
            restore_url="http://127.0.0.1:8001/restore", live_key="", restore_key="",
            copy_url="", copy_key="",
        )
        headers = {
            "Content-Type": "application/octet-stream",
            "X-EraSeMap-Subject": "7",
            "X-EraSeMap-Checkpoint": "v1",
            "X-EraSeMap-Revision": options["revision"],
        }

        def execute(status, **override):
            return api("audit-restore-both", status, headers={**headers, **override}, data=b"old")

        execute(403, Origin="https://invalid.example")
        execute(401, Authorization="Bearer invalid")
        execute(400, **{"X-EraSeMap-Revision": ""})
        execute(409)
        saved = api(
            "audit-probes", subject="7", input_type="text",
            target="target", target_rule="equals", target_value="yes",
            control="control", control_rule="equals", control_value="ok",
        )
        execute(409)
        headers["X-EraSeMap-Revision"] = saved["revision"]
        execute(409, **{"X-EraSeMap-Subject": "abc"})
        execute(409, **{"X-EraSeMap-Checkpoint": "../v1"})
        assert not calls
        result = execute(200)
        assert "private remote exception" not in str(result)
        for kind in ("model", "qdrant"):
            if failure in (kind, "both"):
                assert kind in result["errors"] and kind not in result["reports"]
            else:
                assert result["reports"][kind]["subject"] == "7"
        execute(409)
        assert calls == [("qdrant", "7"), ("model", "7")]


def test_adam_panel(monkeypatch, source):
    request = dict(dataset="har", owner="17", seed="17")
    with session(monkeypatch, source) as (api, origin):
        assert b"adam-" in call(origin, "/adam.js")
        api("adam", 403, headers={"Origin": "https://invalid.example"}, **request)
        api("adam", 400, dataset="emg")
        for change in (dict(dataset="other"), dict(owner="2"), dict(seed="1"), dict(owner="017")):
            api("adam", 409, **{**request, **change})
        with monkeypatch.context() as m:
            def damage(*args):
                raise ValueError("corrupted checkpoint")
            m.setattr(live, "run_adam", damage)
            api("adam", 409, **request)
        row = api("adam", **request)
        assert row["passed"] and row["owner"] == 17 and row["after_changes"] == 0
        assert row["sensitivity"][1]["calibrated"] == 306
        replay = {x["kind"]:x for x in row["rollback"]["cases"]}
        assert replay["paired"]["verified_next"] and replay["paired"]["corrected"] == 4
        assert replay["moments"]["result"] == "DECLINED"


def test_label_panel(monkeypatch, source):
    from erasemap import live_label_audit

    def service(url, header, key, body, **kwargs):
        old = ":8002/" in url
        return dict(
            model_version="copy" if old else "new",
            predictions=[int(x[0] >= (0.51 if old else 0.5)) for x in body["inputs"]],
        )

    monkeypatch.setattr(live_label_audit, "_service_json", service)
    with session(monkeypatch, source) as (api, origin):
        assert b"label-" in call(origin, "/labels.js")
        args = dict(dataset="har", seed="17", owner="7")
        api("labels", 403, headers={"Origin": "https://invalid.example"}, **args)
        row = api("labels", **args)
        scenario = dict(revision=row["revision"], source="two", index="0", budget="8",
                        criterion="robust", change="1", service="ok")
        assert not {"neighbours", "shadows", "probe_digest"}.intersection(row["design"])
        api("step-policy", 403, headers={"Origin": "https://bad"}, mode="pairs", **scenario)
        api("step-policy", 409, mode="other", **scenario)
        for mode in ("pairs", "original", "expanded"):
            answer = api("step-policy", mode=mode, **scenario)
            assert answer["status"] == "INCONCLUSIVE"
            assert answer["strategies"][mode] == answer["comparison"]["journal"]
            assert answer["strategies"]["pairs"] == 8
            assert answer["strategies"]["original"] == 0
            assert answer["strategies"]["expanded"] == 4
            bad = api("step-policy", mode=mode, **dict(scenario,service="broken"))
            assert "strategies" not in bad and "comparison" not in bad
        api("step-check", 403, headers={"Origin": "https://invalid.example"}, **scenario)
        api("step-check", 409, **dict(scenario, revision="expired"))
        assert api("step-check", **scenario)["status"] == "INCONCLUSIVE"
        for service_state in ("broken", "missing"):
            out = api("step-check", **dict(scenario, service=service_state))
            assert out["status"] == "UNVERIFIED" and out["signature"] is None
        assert row["base"]["changes"]["stale"] == []
        assert row["design"]["results"]["4"]["shadow"]["outside"] == 8
        options = api(
            "audit-connect-model", live_url="http://127.0.0.1:8001/predict",
            copy_url="http://127.0.0.1:8002/predict", restore_url="",
            live_key="", copy_key="", restore_key="",
        )
        fields = dict(revision=options["revision"], depth="12", pairs="0,0\n1,1")
        api("audit-labels", 403, headers={"Origin": "https://invalid.example"}, **fields)
        for edit in (dict(depth="3"), dict(pairs="0\n0.1"), dict(revision="wrong")):
            api("audit-labels", 409, **{**fields, **edit})
        audit = api("audit-labels", **fields)
        assert audit["raw"] == 0 and audit["refined"] == 1
        assert audit["differences"][0]["numerator"] == 2048
        assert (audit["live_calls"], audit["copy_calls"]) == (15, 2)
        api("audit-neighbours", 403, headers={"Origin": "https://invalid.example"}, **fields)
        api("audit-neighbours", 409, **dict(fields, revision="changed"))
        rich = api("audit-neighbours", **fields)
        assert (rich["live_calls"], rich["copy_calls"]) == (18, 5)
        assert rich["stability"]["mismatches"] == 1 and rich["stability"]["lower"] == 0
        assert "inputs" not in rich and "revision" not in rich
        assert "inputs" not in audit and "revision" not in audit


def test_partial_log_and_gap_endpoints(monkeypatch, source):
    from erasemap import live_label_audit

    def service(url, header, key, body, **kwargs):
        old = url.endswith("copy")
        return dict(
            model_version="copy" if old else "live",
            predictions=[int(old)] * len(body["inputs"]),
        )

    monkeypatch.setattr(live_label_audit, "_service_json", service)
    with session(monkeypatch, source) as (api, _origin):
        fields = dict(seed="1877", speaker="4", first="6", second="5", source="stale",
                      scope="gap", budget="8", change="0")
        hand = dict(seed="2309", user="0", first="1", second="3", source="stale",
                    scope="complete", steps="2", change="0")
        repair = dict(
            dataset="mhealth", excluded="1", fault="hidden", policy="cycle", loss="0", csv=""
        )
        fork = dict(dataset="chest", excluded="1", csv="", packet="", digest="",
                    places="8", fault="old")
        api("forks", 403, headers={"Origin": "https://invalid.example"}, **fork)
        api("forks", 409, **dict(fork, places="2"))
        api("forks", 409, **dict(fork, fault="packet"))
        result = api("forks", **fork)
        assert result["after"]["changed"] == 166
        assert result["repaired"]["changed"] == 0
        api("repair", 403, headers={"Origin": "https://invalid.example"}, **repair)
        api("repair", 409, **dict(repair, excluded="9"))
        assert api("repair", **repair)["continued"]["changed"] == 3
        reader = dict(
            recipient="a",
            dataset="mhealth",
            csv="",
            drop="5",
            blocked="",
            lost="",
            cap="1",
            protect="1",
        )
        api("reader-prepare", 403, headers={"Origin": "https://invalid.example"}, **reader)
        calc = api("reader-prepare", **reader)
        assert "packet" not in calc and not calc["history"]["count"]
        issuance = dict(reader, revision=calc["revision"])
        for action in ("issue", "local", "example", "import"):
            api("reader-" + action, 403, headers={"Origin": "https://invalid.example"})
        assert api("reader-example", case="lost")["after"] == [4]
        assert api("reader-local", **issuance)["retained"] == 2359
        result = api("reader-issue", **issuance)
        api("reader-issue", 409, **issuance)
        assert result["history"]["count"] == 1
        imported = api(
            "reader-import",
            dataset="mhealth",
            csv="",
            recipient="b",
            packet=result["packet"],
            digest=result["digest"],
        )
        assert imported["history"]["exposed"] == [1]
        assert calc["plan"]["read"] == 343
        args = {k: result[k] for k in ("packet", "digest")}
        api("reader-open", 403, headers={"Origin": "https://invalid.example"}, **args)
        api("reader-open", 409, **dict(args, digest="0" * 64))
        assert api("reader-open", **args)["retained"] == 2359
        assert "packet" not in api("reader-prepare", **dict(reader, cap="0"))
        own = dict(reader, recipient="total", cap="0")
        for k in ("prepare", "issue", "local"):
            api("reader-total-" + k, 403, headers={"Origin": "https://invalid.example"})
        v = api("reader-total-prepare", **own)
        assert v["plan"]["read"] == 0 and v["comparison"]["parts"]["status"] == "LIMIT"
        req = dict(own, revision=v["revision"])
        api("reader-issue", 409, **req)
        local = api("reader-total-local", **req)
        assert local["refit"]["extra"] == 12 and local["refit"]["retained"] == 2359
        item = api("reader-total-issue", **req)
        assert len(item["packet"].encode()) == local["refit"]["bytes"]
        assert local["mode"] == "total" and item["history"]["exposed"] == []
        old = dict(packet=item["packet"], digest=item["digest"])
        assert api("reader-open", **old)["model"] == local["model"]
        assert api("reader-total-prepare", **dict(own, drop="4,5"))["status"] == "DIFFERENCE"
        api("reader-total-issue", 409, **req)
        api("consensus", 403, headers={"Origin": "https://invalid.example"}, **hand)
        api("consensus", 409, **dict(hand, user="4"))
        assert api("consensus", **hand)["arms"][0]["status"] == "INCONSISTENT"
        assert api("consensus", **dict(hand, scope="open"))["arms"][0]["robust"] is None
        api("gap", 403, headers={"Origin": "https://invalid.example"}, **fields)
        api("gap", 409, **dict(fields, first="0"))
        assert api("gap", **fields)["arms"][1]["witness"] == [0, 1, 5, 6]
        options = api(
            "audit-connect-model", live_url="http://127.0.0.1:8001/live",
            copy_url="http://127.0.0.1:8002/copy", restore_url="",
            live_key="", copy_key="", restore_key="",
        )
        args = dict(revision=options["revision"], errors="1", inputs="0\n1",
                    scope="complete", alternatives="")
        api("audit-gap", 403, headers={"Origin": "https://invalid.example"}, **args)
        api("audit-gap", 409, **dict(args, revision="replaced"))
        assert api("audit-gap", **args)["witness"] == [0, 1]
        assert api("audit-gap", **dict(args, scope="open"))["witness"] is None
        trial = dict(dataset="hand", context="4", example="4")
        api("rank", 403, headers={"Origin": "https://invalid.example"}, **trial)
        api("rank", 409, **dict(trial, context="49"))
        check_rank = api("rank", **trial)["trials"]
        assert [item["status"] for item in check_rank] == [
            "INCONCLUSIVE", "INCONCLUSIVE", "UNUSUAL", "UNUSUAL"
        ]
        sample = dict(args, scope="sample", alternatives="0,0\n"*20)
        api("audit-gap", 409, **dict(sample, alternatives="0,0"))
        a = api("audit-gap", **sample)
        assert a["schema"] == "erasemap.live-rank.v1" and len(a["calibration"][0]) == 20
        dual = dict(args, scope="modes", alternatives="0,0\n"*20 + "|\n"+"1,1\n"*20)
        assert api("audit-gap", **dual)["status"] == "INCONCLUSIVE"
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        from erasemap.step_record import StepRecord

        event = StepRecord(Ed25519PrivateKey.generate())
        event._ready, event._completed = True, 2
        record = event.seal("copy").decode()
        signed = dict(dual, pin=event.pin)
        forbidden = {"Origin": "https://invalid.example"}
        api("audit-recorded", 403, headers=forbidden, **signed)
        api("audit-recorded", 409, **dict(signed, pin="bad"))
        api("audit-recorded", 409, **dict(signed, scope="sample"))
        revision = options["revision"]
        first = api("audit-recorded", **signed)["challenge"]
        assert first
        request = dict(challenge=first, revision=revision, record=record)
        api("audit-review", 403, headers=forbidden, **request)
        assert api("audit-review", **request)["status"] == "UNUSUAL"
        api("audit-review", 409, **request)
        second = api("audit-recorded", **signed)["challenge"]
        assert second != first
        api("audit-review", 409, **request)
        request["challenge"] = second
        api("audit-review", 409, **dict(request, record="{}"))
        api("audit-review", 409, **request)
        request["challenge"] = api("audit-recorded", **signed)["challenge"]
        api("audit-review", 409, **dict(request, revision="expired"))
        request["challenge"] = api("audit-recorded", **signed)["challenge"]
        api("audit-gap", **dual)
        api("audit-review", 409, **request)
        same = dict(signed, alternatives="0,0\n"*20 + "|\n" + "0,0\n"*20)
        assert not api("audit-recorded", **same)["challenge"]


def test_signed_state_binds_copy(monkeypatch, source):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from erasemap import model_seal
    from erasemap.step_record import StepRecord

    key = Ed25519PrivateKey.generate()
    signer = Ed25519PrivateKey.generate()
    state = dict(model="a"*64,optimizer="b"*64,layout="c"*64)
    record = StepRecord(key)
    record._snapshot, record._completed, record._ready = state, 3, True
    raw = record.seal_state("same",signer.public_key()).decode()
    replies = []

    def observe(url, header, token, body, **kw):
        assert set(body) == {"inputs","audit_challenge"} and url.endswith("copy")
        if not replies:
            replies.append(model_seal.observation(signer,"same",body["audit_challenge"],
                           body["inputs"],[0,1],dict(state,optimizer="e"*64)))
        return replies[0]

    monkeypatch.setattr(model_seal,"_service_json",observe)
    with session(monkeypatch,source) as (api,_origin):
        args = dict(inputs="0\n1",record=raw,pin=record.pin,revision="none")
        api("audit-state",409,**args)
        args["revision"]=api(
            "audit-connect-model",live_url="http://127.0.0.1:8123/live",
            copy_url="http://127.0.0.1:8123/copy",restore_url="",
            live_key="",copy_key="",restore_key="",
        )["revision"]
        api("audit-state",403,headers={"Origin":"https://invalid.example"},**args)
        api("audit-state",409,**dict(args,record="{}"))
        api("audit-state",409,**dict(args,revision="expired"))
        assert not replies
        assert api("audit-state",**args)["changed"] == ["optimizer"]
        api("audit-state",409,**args)


def test_basket_unlearning(monkeypatch,source):
    with session(monkeypatch,source) as (api,origin):
        assert b"basket" in call(origin,"/basket.js")
        args=dict(source="retail",owner="317",stride="1")
        api("basket",403,headers={"Origin":"https://invalid.example"},**args)
        api("basket",400,**dict(args,owner=317))
        for bad in [dict(stride="2"),dict(owner="434"),dict(source="no")]:
            api("basket",409,**(args|bad))
        r=api("basket",**args)
        assert (r["replay"],r["suffix"],r["stale"]["flips"])==(22,444,1)
        assert r["reference"]==r["restored"]

        api("basket-index",403,headers={"Origin":"https://invalid.example"},source="click",owner="1")
        api("basket-index",409,source="click",owner="604")
        v=api("basket-index",source="click",owner="1")
        assert v["case"]["target"]==1192 and v["case"]["stale"]==[1192]
        assert v["repaired"]==v["case"]["clean"]
        assert v["case"]["target"] not in v["case"]["clean"]+v["case"]["old"]
