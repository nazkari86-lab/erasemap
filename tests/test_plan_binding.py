"""Approval must cover the rows that will actually be removed."""

from __future__ import annotations

import json
import sqlite3
import sys
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, call

import pytest

from erasemap.live_stores import Store, StoreError, execute, inspect, prepare, preview


@pytest.fixture
def target(tmp_path: Path) -> Store:
    store = Store("target", "sqlite", str(tmp_path / "test.db"), "items", "owner", "", True)
    with closing(sqlite3.connect(store.location)) as db, db:
        db.executescript(
            """
            CREATE TABLE items (id INTEGER PRIMARY KEY, owner TEXT, value, payload);
            INSERT INTO items VALUES (1, 'T1', 'secret-one', X'00FFAB'),
                                     (2, 'T1', 'secret-two', NULL),
                                     (3, 'T2', 'retained', NULL);
            """
        )
    return store


def change(store: Store, sql: str) -> None:
    with closing(sqlite3.connect(store.location)) as db, db:
        db.executescript(sql)


@pytest.mark.parametrize(
    "mutation",
    [
        "DELETE FROM items WHERE id=2; INSERT INTO items VALUES (4,'T1','secret-two',NULL)",
        "UPDATE items SET value='changed' WHERE id=2",
        "UPDATE items SET payload=X'00FFAC' WHERE id=1",
        "UPDATE items SET value=CASE id WHEN 1 THEN 'secret-two' ELSE 'secret-one' END "
        "WHERE owner='T1'",
    ],
    ids=["key", "text", "blob", "swapped-values"],
)
def test_same_count_replacement_rejects_stale_approval(target: Store, mutation: str) -> None:
    stores = (target,)
    original = prepare(stores, "T1")
    change(target, mutation)
    current = prepare(stores, "T1")
    assert current["stores"] == original["stores"]
    assert current["plan_digest"] != original["plan_digest"]
    with pytest.raises(StoreError, match="Plan changed"):
        execute(stores, "T1", original["plan_digest"])
    assert prepare(stores, "T1")["plan_digest"] == current["plan_digest"]
    result = execute(stores, "T1", current["plan_digest"])
    assert result["changes"] == [{"name": "target", "deleted": 2}]
    assert inspect(stores, "T2")["stores"][0]["count"] == 1


@pytest.mark.parametrize("update", ["id=4", "payload=X'10'"], ids=["key", "value"])
def test_recheck_content_inside_sqlite_write_transaction(
    target: Store, monkeypatch: pytest.MonkeyPatch, update: str
) -> None:
    stores = (target,)
    digest = prepare(stores, "T1")["plan_digest"]
    connect = sqlite3.connect
    statements: list[str] = []

    def race(database: str, *, uri: bool, timeout: float) -> sqlite3.Connection:
        if database.endswith("?mode=rw"):
            with closing(connect(target.location)) as writer, writer:
                writer.execute(f"UPDATE items SET {update} WHERE id=1")
        db = connect(database, uri=uri, timeout=timeout)
        if database.endswith("?mode=rw"):
            db.set_trace_callback(lambda sql: statements.append(" ".join(sql.split()[:2])))
        return db

    monkeypatch.setattr(sqlite3, "connect", race)
    result = execute(stores, "T1", digest)
    assert result["changes"] == [{"name": "target", "error": "Snapshot changed."}]
    assert result["after"]["stores"][0]["count"] == 2
    assert statements.index("BEGIN IMMEDIATE") < statements.index("SELECT *")
    assert "DELETE FROM" not in statements


def test_sqlite_multiset_ignores_scan_order_and_other_subjects(target: Store) -> None:
    change(
        target,
        """
        DROP TABLE items;
        CREATE TABLE items(owner, value);
        INSERT INTO items VALUES ('T1','a'), ('T1','a'), ('T1','b'), ('T2','c');
        """,
    )
    digest = prepare((target,), "T1")["plan_digest"]
    change(target, "DELETE FROM items; INSERT INTO items VALUES ('T1','b'),('T1','a'),('T1','a')")
    assert prepare((target,), "T1")["plan_digest"] == digest
    change(target, "UPDATE items SET value='b' WHERE rowid=2")
    assert prepare((target,), "T1")["plan_digest"] != digest


def test_sqlite_storage_classes_and_field_boundaries(target: Store) -> None:
    digests = set()
    for value, payload in [
        ("1", "NULL"),
        ("1.0", "NULL"),
        ("'1'", "NULL"),
        ("X'31'", "NULL"),
        ("NULL", "NULL"),
        ("''", "NULL"),
        ("X''", "NULL"),
        ("'ab'", "'c'"),
        ("'a'", "'bc'"),
    ]:
        change(target, f"UPDATE items SET value={value}, payload={payload} WHERE id=1")
        plan = prepare((target,), "T1")
        assert plan["unavailable_stores"] == 0
        assert plan["plan_digest"] not in digests
        digests.add(plan["plan_digest"])


def test_private_content_and_configured_preview(target: Store) -> None:
    stores = (replace(target, preview_columns=("id", "payload")),)
    plan = prepare(stores, "T1")
    report = inspect(stores, "T1")
    assert plan.keys() == report.keys() | {"plan_digest"}
    assert plan["stores"] == report["stores"]
    assert preview(stores, "T1", target.name)["rows"] == [[1, "[binary]"], [2, None]]
    result = execute(stores, "T1", plan["plan_digest"])
    encoded = json.dumps([plan, report, result])
    for private in ("secret-one", "secret-two", "00ffab", target.location, "payload"):
        assert private not in encoded.lower()


def test_composite_key_and_hidden_fields_beyond_preview(target: Store) -> None:
    change(
        target,
        """
        DROP TABLE items;
        CREATE TABLE items(owner TEXT, seq INTEGER, data BLOB, PRIMARY KEY(owner, seq))
            WITHOUT ROWID;
        WITH RECURSIVE ids(i) AS (VALUES(1) UNION ALL SELECT i+1 FROM ids WHERE i<60)
            INSERT INTO items SELECT 'T1', i, X'00' FROM ids;
        """,
    )
    stores = (replace(target, preview_columns=("seq",)),)
    original = prepare(stores, "T1")
    assert preview(stores, "T1", target.name)["truncated"]
    change(target, "UPDATE items SET data=X'01' WHERE seq=60")
    with pytest.raises(StoreError, match="Plan changed"):
        execute(stores, "T1", original["plan_digest"])
    fresh = prepare(stores, "T1")
    change(target, "UPDATE items SET seq=61 WHERE seq=60")
    with pytest.raises(StoreError, match="Plan changed"):
        execute(stores, "T1", fresh["plan_digest"])
    assert inspect(stores, "T1")["stores"][0]["count"] == 60


def test_all_writable_stores_checked_before_first_delete(target: Store) -> None:
    change(target, "CREATE TABLE other AS SELECT * FROM items")
    stores = (target, replace(target, name="other", table="other"))
    digest = prepare(stores, "T1")["plan_digest"]
    change(target, "UPDATE other SET value='new' WHERE id=2")
    with pytest.raises(StoreError, match="Plan changed"):
        execute(stores, "T1", digest)
    assert [s["count"] for s in inspect(stores, "T1")["stores"]] == [2, 2]


def test_unreadable_values_do_not_fall_back_to_counts(target: Store) -> None:
    change(target, "UPDATE items SET value=CAST(X'FF' AS TEXT) WHERE id=1")
    assert inspect((target,), "T1")["stores"][0]["count"] == 2
    read_only = (replace(target, allow_delete=False),)
    plan = prepare(read_only, "T1")
    assert plan["stores"][0]["count"] == 2
    assert execute(read_only, "T1", plan["plan_digest"])["changes"] == []
    blocked = prepare((target,), "T1")
    assert blocked["status"] == "UNVERIFIED"
    with pytest.raises(StoreError, match="unavailable"):
        execute((target,), "T1", blocked["plan_digest"])
    assert inspect((target,), "T1")["stores"][0]["count"] == 2


def test_redis_hash_order_and_watched_replacement(monkeypatch: pytest.MonkeyPatch) -> None:
    factory = MagicMock()
    client = factory.from_url.return_value.__enter__.return_value
    pipe = client.pipeline.return_value.__enter__.return_value
    monkeypatch.setitem(
        sys.modules, "redis", SimpleNamespace(Redis=factory, RedisError=RuntimeError)
    )
    cache = Store("cache", "redis", "redis://invalid", "", "", "app:{subject}", True)
    client.exists.return_value = 1
    client.type.return_value = pipe.type.return_value = b"hash"
    client.hgetall.return_value = {b"k1": b"private", b"k2": b"\xff"}
    plan = prepare((cache,), "T1")
    assert plan["stores"][0]["count"] == 1
    client.hgetall.return_value = {b"k2": b"\xff", b"k1": b"private"}
    assert prepare((cache,), "T1")["plan_digest"] == plan["plan_digest"]
    pipe.hgetall.return_value = {b"k1": b"changed", b"k2": b"\xff"}
    result = execute((cache,), "T1", plan["plan_digest"])
    assert result["changes"] == [{"name": "cache", "error": "Snapshot changed."}]
    assert "private" not in json.dumps(result)
    pipe.assert_has_calls([call.watch("app:T1"), call.type("app:T1"), call.hgetall("app:T1")])
    pipe.delete.assert_not_called()
    client.hgetall.return_value = pipe.hgetall.return_value
    with pytest.raises(StoreError, match="Plan changed"):
        execute((cache,), "T1", plan["plan_digest"])
    client.type.return_value = b"stream"
    assert prepare((cache,), "T1")["unavailable_stores"] == 1
    assert inspect((cache,), "T1")["stores"][0]["count"] == 1
    assert prepare((replace(cache, allow_delete=False),), "T1")["stores"][0]["count"] == 1


def test_postgres_rechecks_binary_row_hashes_after_lock(monkeypatch: pytest.MonkeyPatch) -> None:
    connect = MagicMock()
    cursor = connect.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
    sql = SimpleNamespace(Identifier=lambda *parts: ".".join(parts), SQL=str)
    monkeypatch.setitem(
        sys.modules, "psycopg", SimpleNamespace(connect=connect, sql=sql, Error=RuntimeError)
    )
    pg = Store("pg", "postgresql", "postgresql://invalid", "public.items", "owner", "", True)
    a, b, c = [(sha256(chunk).digest(),) for chunk in (b"one", b"two", b"replacement")]
    table = ("r", 12)
    cursor.fetchone.side_effect = [table, table, table, (False,) * 3, table, (2,)]
    cursor.__iter__.side_effect = [iter([a, b]), iter([b, a]), iter([a, c])]
    digest = prepare((pg,), "T1")["plan_digest"]
    result = execute((pg,), "T1", digest)
    assert result["changes"] == [{"name": "pg", "error": "Snapshot changed."}]
    assert result["after"]["stores"][0]["count"] == 2
    queries = [op.args[0] for op in cursor.execute.call_args_list]
    lock = next(i for i, query in enumerate(queries) if query.startswith("LOCK TABLE"))
    assert any("pg_catalog.record_send" in query for query in queries[lock + 1 :])
    assert not any(query.startswith("DELETE") for query in queries)


def test_approval_screen_is_bound_to_the_same_rows(target, monkeypatch):
    import erasemap.live_stores as live

    stores = (replace(target, preview_columns=("id",)),)
    report = live.review(stores, "T1")
    assert report["examples"][0]["rows"] == [[1], [2]]
    assert "secret" not in json.dumps(report)
    original = live.preview

    def concurrent(*args, **kwargs):
        change(target, "UPDATE items SET value='different' WHERE id=2")
        return original(*args, **kwargs)

    monkeypatch.setattr(live, "preview", concurrent)
    with pytest.raises(StoreError, match="Snapshot changed"):
        live.review(stores, "T1")
