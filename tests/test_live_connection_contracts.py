"""Small service contract tests. Real Docker replay is tracked separately in the offline kit."""

from __future__ import annotations

import io
import json
import sys
from email.message import Message
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import MagicMock
from urllib.parse import urlsplit

import pytest

from erasemap import live_audit_panel as ui
from erasemap import live_external_audit as audit
from erasemap import live_stores as stores
from erasemap.live_stores import StoreError


def test_snapshot_recovery_validates_length_checksum_and_target(monkeypatch):
    snapshot = b"temporary snapshot bytes"
    active = "http://127.0.0.1:6333"
    created = []
    exists = False
    success = False

    def service(url, key, header, data, headers, timeout):
        assert url.startswith(active + "/collections/") and key == "ephemeral"
        collection = urlsplit(url).path.split("/")[2]
        if "/snapshots/upload" in url:
            assert collection.startswith("erasemap_restore_") and collection != "working"
            assert sha256(snapshot).hexdigest() in url
            wire = b"".join(data)
            assert len(wire) == int(headers["Content-Length"]) and snapshot in wire
            if success:
                created.append(collection)
            return dict(status="ok", result=success)
        if "/exists" in url:
            result = {"exists": exists}
        elif "/points/count" in url:
            result = {"count": int(collection in created)}
        elif "/points/scroll" in url:
            result = {"points": [{"id": 14, "payload": {"owner": 1}}] if collection in created else []}
        else:
            result = {"payload_schema": {"owner": {"data_type": "integer"}}}
        return {"status": "ok", "result": result}

    monkeypatch.setattr(audit, "_service_request", service)
    monkeypatch.setattr(ui, "_service_request", service)
    panel = ui.AuditPanel(None)
    settings = dict(
        url=active,
        key="ephemeral",
        field="owner",
        subject_type="integer",
        collection="working",
        restored="",
    )
    for bad in [
        dict(restored="working"),
        dict(collection=""),
        dict(key="bad key"),
        dict(field=""),
        dict(vectors="bad"),
    ]:
        with pytest.raises(StoreError):
            panel.connect_qdrant({**settings, **bad})
    panel.connect_qdrant(settings)
    with pytest.raises(StoreError):
        panel.compare("NaN", "qdrant")
    exists = True
    with pytest.raises(StoreError):
        panel.restore_qdrant("1", io.BytesIO(snapshot), len(snapshot))
    exists = False
    with pytest.raises(StoreError):
        panel.restore_qdrant("1", io.BytesIO(snapshot), len(snapshot))
    assert "restored" not in panel.audit.qdrant
    success = True
    result = panel.restore_qdrant("1", io.BytesIO(snapshot), len(snapshot))
    assert result["returned"] and result["live_stable"]
    assert result["recovery"]["collection"] == created[0]
    assert "ephemeral" not in json.dumps(result)


def test_file_targets_model_probes_and_inconclusive_service(tmp_path, monkeypatch):
    endpoint = "http://127.0.0.1:6000"
    working = {"url": endpoint, "collection": "working", "key_env": "ERA_TMP_KEY"}
    previous = {"url": endpoint, "collection": "copy"}
    qdrant = dict(payload_field="person", subject_type="keyword", live=working, restored=previous)
    model = dict(
        live=dict(url=endpoint + "/live"),
        restored=dict(url=endpoint + "/old"),
        probes="probes.json",
    )
    config = tmp_path / "audit.json"

    def load(q=qdrant, m=model):
        config.write_text(json.dumps(dict(qdrant=q, model=m)))
        return audit.load_external_audit(config)

    monkeypatch.delenv("ERA_TMP_KEY", raising=False)
    with pytest.raises(ValueError):
        load()
    monkeypatch.setenv("ERA_TMP_KEY", "sensitive")
    for change in [
        dict(payload_field=""),
        dict(subject_type="other"),
        dict(restored=working),
        dict(restored=None),
        dict(live={}),
        dict(live={**working, "collection": ""}),
        dict(extra=True),
        dict(live={**working, "key_env": "bad name"}),
    ]:
        with pytest.raises(ValueError):
            load(q={**qdrant, **change})
    for change in [
        dict(probes=""),
        dict(restored=model["live"]),
        dict(live={}),
        dict(unexpected=True),
    ]:
        with pytest.raises(ValueError):
            load(m={**model, **change})
    check = load()
    assert "sensitive" not in json.dumps(check.options())
    probe = tmp_path / "probes.json"
    good = [
        dict(name="target", role="subject", input="left", rule="contains", value="old"),
        dict(name="control", role="control", input="right", rule="equals", value="stable"),
    ]
    for invalid in [
        [],
        {},
        {"p": []},
        {"p": [{}, {}]},
        {"p": [good[0], good[0]]},
        {"p": [good[0], {**good[1], "value": 1}]},
        {"p": [good[0], {**good[1], "role": "subject"}]},
    ]:
        probe.write_text(json.dumps(invalid))
        with pytest.raises(StoreError):
            check.for_model_run("p")
    probe.write_text(json.dumps({"p": good}))
    run = check.for_model_run("p")
    probe.write_text("{}")

    def respond(url, *_):
        if url.endswith("/old"):
            return dict(model_version="old", predictions=["old value", "stable"])
        return dict(model_version="current", predictions=["new", "stable"])

    monkeypatch.setattr(audit, "_service_json", respond)
    assert run.compare("p", "model")["returned"]
    assert run.observe("p", "model", "restored", "other")["status"] == "UNVERIFIED"
    assert run.observe("p", "qdrant", "live")["status"] == "UNVERIFIED"
    monkeypatch.setattr(
        audit, "_service_json", lambda *_: dict(model_version="old", predictions=[])
    )
    assert run.observe("p", "model", "restored")["status"] == "UNVERIFIED"
    panel = ui.AuditPanel(None)
    args = dict(
        live_url=endpoint + "/a",
        copy_url=endpoint + "/a",
        live_key="",
        copy_key="",
        restore_key="",
        restore_url="",
    )
    with pytest.raises(StoreError):
        panel.connect_model(args)
    panel.connect_model({**args, "copy_url": endpoint + "/b"})
    with pytest.raises(StoreError):
        panel.compare("p", "model")


@pytest.mark.parametrize(
    "url",
    [
        "https://bad host",
        "http://example.com",
        "http://127.0.0.1:0",
        "https://example.com?key=value",
        "https://user:pass@example.com",
    ],
)
def test_reject_invalid_service_endpoint(url):
    with pytest.raises(ValueError):
        audit._endpoint(url, base=True)


def test_incomplete_and_oversized_responses(monkeypatch):
    for raw in [b"[]", b"bad", b'{"x":NaN}', b'{"x":1,"x":2}', b"x" * (audit._MAX_BYTES + 1)]:
        def response(*args, raw=raw, **kwargs):
            body = io.BytesIO(raw)
            body.status = 200
            body.headers = Message()
            return body
        monkeypatch.setattr(audit._OPENER, "open", response)
        with pytest.raises(StoreError):
            audit._service_json("http://127.0.0.1:6000", "Authorization", "temporary", {})
    for kind, rule, value, row in [
        ("text", "equals", "", "test"),
        ("wrong", "equals", "x", "y"),
        ("scalar", "at_least", "NaN", "5"),
        ("numbers", "at_most", "3", "1,inf"),
        ("scalar", "at_most", "2", "NaN"),
        ("text", "unknown", "x", "y"),
    ]:
        with pytest.raises(ValueError):
            audit.panel_model_probe("probe", "subject", rule, value, row, kind)
    assert audit.panel_model_probe("probe", "subject", "at_least", "1", "2,3", "numbers")[
        "input"
    ] == [2.0, 3.0]


def test_frozen_store_configuration(tmp_path, monkeypatch):
    config = tmp_path / "stores.json"
    sql = dict(
        name="accounts", kind="sqlite", path="accounts.db", table="users", subject_column="owner"
    )
    cache = dict(name="session", kind="redis", url_env="TMP_CACHE", key="session:{subject}")
    pg = dict(
        name="orders", kind="postgresql", dsn_env="TMP_PG", table="orders", subject_column="id"
    )
    monkeypatch.delenv("TMP_CACHE", raising=False)
    monkeypatch.delenv("TMP_PG", raising=False)
    for entries in [
        [],
        {},
        [1],
        [{}],
        [{**sql, "name": "?"}],
        [{**sql, "allow_delete": "yes"}],
        [{**sql, "label": " "}],
        [{**cache, "key": "prefix"}],
        [{**cache, "key": "{subject}"}],
        [{**sql, "preview_columns": ["x", "x"]}],
        [{**sql, "preview_columns": 1}],
        [{**sql, "path": ""}],
        [{**sql, "unused": "item"}],
        [sql, sql],
        [sql, {**sql, "name": "copy"}],
    ]:
        config.write_text(json.dumps({"stores": entries}))
        with pytest.raises(ValueError):
            stores.load_stores(config)
    config.write_text('{"stores":[],"stores":[]}')
    with pytest.raises(ValueError):
        stores.load_stores(config)
    config.write_text(json.dumps({"stores": [cache, pg]}))
    items = stores.load_stores(config)
    plan = stores.prepare(items, "abc")
    assert plan["unavailable_stores"] == 2
    with pytest.raises(StoreError):
        stores.execute(items, "abc", plan["plan_digest"])
    with pytest.raises(StoreError):
        stores.preview(items, "abc", "orders")
    monkeypatch.setenv("TMP_PG", "https://bad")
    with pytest.raises(ValueError):
        stores.load_stores(config)


def test_conditional_deletion_on_optional_clients(monkeypatch):
    # Deterministic transaction doubles. No connector or server is needed by core CI.
    fake = MagicMock()
    client = fake.from_url.return_value.__enter__.return_value
    client.exists.return_value = 1
    pipe = client.pipeline.return_value.__enter__.return_value
    pipe.exists.return_value = 1
    pipe.execute.return_value = [1]
    monkeypatch.setitem(sys.modules, "redis", SimpleNamespace(Redis=fake, RedisError=RuntimeError))
    store = stores.Store("cache", "redis", "redis://localhost", "", "", "app:{subject}", True)
    assert stores._operate(store, "abc") == 1
    assert stores._operate(store, "abc", 1) == 1
    pipe.watch.assert_called_once_with("app:abc")
    pipe.delete.assert_called_once_with("app:abc")
    pipe.exists.return_value = 0
    with pytest.raises(StoreError):
        stores._operate(store, "abc", 1)
    assert pipe.delete.call_count == 1
    sql = SimpleNamespace(Identifier=lambda *p: ".".join(p), SQL=str)
    connect = MagicMock()
    cursor = connect.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
    monkeypatch.setitem(
        sys.modules, "psycopg", SimpleNamespace(connect=connect, sql=sql, Error=RuntimeError)
    )
    pg = stores.Store(
        "pg", "postgresql", "postgresql://localhost", "public.orders", "owner", "", True
    )
    cursor.fetchone.side_effect = [("r", 12), (2,)]
    assert stores._operate(pg, "abc") == 2
    for rows in [[("v", 12)], [("r", 12), (False, False, True)], [("r", 12), (False,) * 3, (1,)]]:
        cursor.fetchone.side_effect = rows
        with pytest.raises(StoreError):
            stores._operate(pg, "abc", 2)
    assert not any(c.args[0].startswith("DELETE") for c in cursor.execute.call_args_list)
    cursor.fetchone.side_effect = [("r", 12), (False,) * 3, (2,)]
    cursor.rowcount = 2
    assert stores._operate(pg, "abc", 2) == 2
    assert cursor.execute.call_args.args[1] == ("abc",)
