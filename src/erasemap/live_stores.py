"""Inspect and optionally delete a declared subject from external stores."""

from __future__ import annotations

import json
import math
import os
import re
import sqlite3
from collections.abc import Iterable
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from hmac import compare_digest
from pathlib import Path
from struct import pack
from typing import Any
from urllib.parse import urlsplit

from erasemap.proof_bundle import commitment

_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,62}")
_SUBJECT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:@+-]{0,127}")
_KEY_PART = re.compile(r"[A-Za-z0-9:._-]*")
_KINDS = {"sqlite", "postgresql", "redis"}


class StoreError(ValueError):
    pass


@dataclass(frozen=True)
class Store:
    name: str
    kind: str
    location: str
    table: str
    column: str
    selector: str
    allow_delete: bool
    label: str = ""
    preview_columns: tuple[str, ...] = ()

    @property
    def scope(self) -> str:
        if self.kind == "redis":
            return self.selector
        return f"{self.table}.{self.column}"

    def identity(self) -> tuple[str, ...]:
        return self.kind, self.location, self.table, self.column, self.selector


def _identifier(value: Any) -> str:
    if not isinstance(value, str) or not _IDENTIFIER.fullmatch(value):
        raise ValueError("Use a simple SQL identifier in the storage configuration.")
    return value


def _load_unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, val in pairs:
        if key in result:
            raise ValueError("Duplicate field in the storage configuration.")
        result[key] = val
    return result


def load_stores(config: Path) -> tuple[Store, ...]:
    payload = json.loads(config.read_text(encoding="utf-8"), object_pairs_hook=_load_unique)
    if not isinstance(payload, dict) or set(payload) != {"stores"}:
        raise ValueError("Use an object with a stores list.")
    entries = payload["stores"]
    if not isinstance(entries, list) or not 1 <= len(entries) <= 16:
        raise ValueError("Configure 1 to 16 storage targets.")
    stores = []
    for row in entries:
        if not isinstance(row, dict):
            raise ValueError("Each storage target must be an object.")
        kind = row.get("kind")
        if not isinstance(kind, str) or kind not in _KINDS:
            raise ValueError("Supported storage types are sqlite, postgresql and redis.")
        name = _identifier(row.get("name"))
        allowed = row.get("allow_delete", False)
        if type(allowed) is not bool:
            raise ValueError("allow_delete must be true or false.")
        label = row.get("label", name)
        if not isinstance(label, str) or not 1 <= len(label.strip()) <= 90:
            raise ValueError("Storage label must contain 1 to 90 characters.")
        base = {"kind", "name", "allow_delete", "label"}
        preview_columns: tuple[str, ...] = ()
        table = column = selector = ""
        if kind == "redis":
            extra = {"url_env", "key"}
            location = os.getenv(_identifier(row.get("url_env")), "")
            key = row.get("key")
            if not isinstance(key, str) or key.count("{subject}") != 1:
                raise ValueError("Redis key must contain one {subject} placeholder.")
            prefix, suffix = key.split("{subject}")
            if not prefix or not _KEY_PART.fullmatch(prefix) or not _KEY_PART.fullmatch(suffix):
                raise ValueError("Redis key needs a fixed prefix and literal characters.")
            selector = key
        else:
            column = _identifier(row.get("subject_column"))
            if kind == "sqlite":
                extra = {"path", "table", "subject_column", "preview_columns"}
                columns = row.get("preview_columns", [])
                if not isinstance(columns, list) or len(columns) > 12:
                    raise ValueError("Configure up to 12 SQLite preview columns.")
                preview_columns = tuple(_identifier(item) for item in columns)
                if len(set(preview_columns)) != len(preview_columns):
                    raise ValueError("Preview columns must be unique.")
                path = row.get("path")
                if not isinstance(path, str) or not path:
                    raise ValueError("SQLite needs a file path.")
                location = str((config.parent / path).resolve())
                table = _identifier(row.get("table"))
            else:
                extra = {"dsn_env", "schema", "table", "subject_column"}
                location = os.getenv(_identifier(row.get("dsn_env")), "")
                table = (
                    f"{_identifier(row.get('schema', 'public'))}.{_identifier(row.get('table'))}"
                )
        if set(row) - (base | extra):
            raise ValueError(f"Unknown field in storage target {name}.")
        if kind != "sqlite" and location:
            try:
                scheme = urlsplit(location).scheme
            except ValueError:
                scheme = ""
            supported = {"redis", "rediss"} if kind == "redis" else {"postgres", "postgresql"}
            if scheme not in supported:
                raise ValueError(f"Invalid connection URL in environment for {name}.")
        stores.append(
            Store(name, kind, location, table, column, selector, allowed, label, preview_columns)
        )
    if len({store.name for store in stores}) != len(stores):
        raise ValueError("Storage names must be unique.")
    if len({store.identity() for store in stores}) != len(stores):
        raise ValueError("Two storage targets have identical mappings.")
    return tuple(stores)


def valid_subject(subject: str) -> None:
    if not _SUBJECT.fullmatch(subject):
        raise StoreError("Use a subject ID of 1 to 128 safe ASCII characters.")


def _sqlite_predicate(db: sqlite3.Connection, store: Store) -> str:
    if sqlite3.sqlite_version_info < (3, 37, 0):
        raise StoreError("Для проверки таблицы требуется SQLite 3.37 или новее.")
    table, column = store.table, store.column
    relation = db.execute(
        "SELECT type FROM pragma_table_list WHERE schema = 'main' AND name = ?", (table,)
    ).fetchone()
    if relation != ("table",):
        raise StoreError("Ordinary SQLite table required.")
    fields = {item[0] for item in db.execute("SELECT name FROM pragma_table_xinfo(?)", (table,))}
    if not {column, *store.preview_columns} <= fields:
        raise StoreError("Configured SQLite column not found.")
    return (
        f"""FROM main."{table}" WHERE typeof("{column}") IN ('text', 'integer') """
        f'AND CAST("{column}" AS TEXT) COLLATE BINARY = ?'
    )


def preview(
    stores: tuple[Store, ...], subject: str, name: str, *, expected: _Snapshot | None = None
) -> dict[str, object]:
    valid_subject(subject)
    store = next((item for item in stores if item.name == name), None)
    if store is None or not store.preview_columns:
        raise StoreError("Preview is not configured for this storage target.")
    uri = Path(store.location).as_uri() + "?mode=ro"
    columns = ", ".join(f'"{column}"' for column in store.preview_columns)
    try:
        with closing(sqlite3.connect(uri, uri=True, timeout=3)) as db:
            db.execute("PRAGMA trusted_schema = OFF")
            db.execute("BEGIN")
            predicate = _sqlite_predicate(db, store)
            if expected is not None:
                _check_snapshot(_read_rows(db, predicate, subject), expected)
            cursor = db.execute(
                f"SELECT {columns} {predicate} ORDER BY {columns} LIMIT 51", (subject,)
            )
            rows = [
                [
                    value[:512]
                    if isinstance(value, str)
                    else "[binary]"
                    if isinstance(value, bytes)
                    else str(value)
                    if isinstance(value, float) and not math.isfinite(value)
                    else value
                    for value in row
                ]
                for row in cursor
            ]
    except sqlite3.Error:
        raise StoreError("Could not read the configured preview columns.") from None
    return {"columns": store.preview_columns, "rows": rows[:50], "truncated": len(rows) > 50}


@dataclass(frozen=True)
class _Snapshot:
    count: int
    digest: str


def _row_digest(values: Iterable[object]) -> bytes:
    """Frame each field, preserving SQLite storage classes and exact binary values."""
    digest = sha256()
    for value in values:
        if value is None:
            digest.update(b"n")
        elif isinstance(value, int):
            digest.update(b"i" + pack(">q", value))
        elif isinstance(value, float):
            digest.update(b"r" + pack(">d", value))
        elif isinstance(value, (str, bytes)):
            raw = value.encode() if isinstance(value, str) else value
            digest.update(b"t" if isinstance(value, str) else b"b")
            digest.update(pack(">Q", len(raw)))
            digest.update(raw)
        else:
            raise StoreError("Unsupported storage value.")
    return digest.digest()


def _multiset(domain: bytes, rows: Iterable[bytes]) -> _Snapshot:
    # Sort fixed-size hashes only. Equal rows must contribute once per occurrence.
    hashes = sorted(rows)
    digest = sha256(domain)
    for item in hashes:
        digest.update(item)
    return _Snapshot(len(hashes), digest.hexdigest())


def _check_snapshot(actual: int | _Snapshot, expected: int | _Snapshot) -> int:
    if actual != expected:
        raise StoreError("Snapshot changed.")
    return actual.count if isinstance(actual, _Snapshot) else actual


def _read_rows(db, predicate, subject):
    cursor = db.execute(f"SELECT * {predicate}", (subject,))
    columns = _row_digest(field[0] for field in cursor.description)
    return _multiset(columns, (_row_digest(row) for row in cursor))


def _sqlite_operation(
    store: Store, subject: str, expected: int | _Snapshot | None, bind: bool
) -> int | _Snapshot:
    mode = "ro" if expected is None else "rw"
    uri = Path(store.location).as_uri() + f"?mode={mode}"
    with closing(sqlite3.connect(uri, uri=True, timeout=3)) as db, db:
        db.execute("PRAGMA trusted_schema = OFF")
        db.execute("PRAGMA foreign_keys = ON")
        if expected is not None:
            db.execute("BEGIN IMMEDIATE")
        predicate = _sqlite_predicate(db, store)
        table = store.table
        current: int | _Snapshot
        if bind:
            current = _read_rows(db, predicate, subject)
        else:
            current = int(db.execute(f"SELECT count(*) {predicate}", (subject,)).fetchone()[0])
        if expected is None:
            return current
        count = _check_snapshot(current, expected)
        if count == 0:
            return 0

        def authorize(
            action: int,
            table_name: str | None,
            unused: str | None,
            database: str | None,
            trigger: str | None,
        ) -> int:
            if action in {sqlite3.SQLITE_DELETE, sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE}:
                if (action, table_name, database, trigger) != (
                    sqlite3.SQLITE_DELETE,
                    table,
                    "main",
                    None,
                ):
                    return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        db.set_authorizer(authorize)
        changes = db.total_changes
        deleted = db.execute(f"DELETE {predicate}", (subject,)).rowcount
        if (
            deleted != count
            or db.total_changes - changes != count
            or db.execute(f"SELECT EXISTS(SELECT 1 {predicate})", (subject,)).fetchone()[0]
        ):
            raise StoreError("Unexpected delete result.")
        return deleted


def _postgres_operation(
    store: Store, subject: str, expected: int | _Snapshot | None, bind: bool
) -> int | _Snapshot:
    try:
        import psycopg
        from psycopg import sql
    except ImportError:
        raise StoreError("Install the EraSeMap live extra to use PostgreSQL.") from None
    schema, table = store.table.split(".")
    relation = sql.Identifier(schema, table)
    column = sql.Identifier(store.column)
    try:
        with (
            psycopg.connect(store.location, connect_timeout=4) as db,
            db.cursor() as cursor,
        ):
            if expected is None:
                cursor.execute("SET TRANSACTION READ ONLY")
            cursor.execute("SET LOCAL statement_timeout = 5000")
            cursor.execute("SET LOCAL lock_timeout = 3000")
            cursor.execute("SET LOCAL row_security = off")
            if expected is not None:
                cursor.execute(
                    sql.SQL("LOCK TABLE ONLY {} IN SHARE ROW EXCLUSIVE MODE").format(relation)
                )
            cursor.execute(
                """SELECT c.relkind, c.oid
                FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = %s AND c.relname = %s""",
                (schema, table),
            )
            entry = cursor.fetchone()
            if entry is None or entry[0] != "r":
                raise StoreError("Ordinary PostgreSQL table required.")
            predicate = sql.SQL('FROM ONLY {} AS t WHERE t.{}::text COLLATE "C" = %s').format(
                relation, column
            )
            if expected is not None:
                cursor.execute(
                    """SELECT
                    EXISTS(SELECT 1 FROM pg_catalog.pg_trigger
                           WHERE tgrelid = %s AND NOT tgisinternal AND tgenabled <> 'D'),
                    EXISTS(SELECT 1 FROM pg_catalog.pg_rewrite WHERE ev_class = %s),
                    EXISTS(SELECT 1 FROM pg_catalog.pg_constraint
                           WHERE contype = 'f' AND confrelid = %s
                           AND confdeltype IN ('c','n','d'))""",
                    (entry[1], entry[1], entry[1]),
                )
                if any(cursor.fetchone() or (True,)):
                    raise StoreError("Table has active triggers, rules or cascading deletes.")
            current: int | _Snapshot
            if bind:
                # Binary records include field types, lengths and NULLs. Only hashes
                # cross the connection, including for bytea and high-precision values.
                projection = sql.SQL("SELECT pg_catalog.sha256(pg_catalog.record_send(ROW(t.*))) ")
                cursor.execute(projection + predicate, (subject,))
                current = _multiset(b"postgresql", (row[0] for row in cursor))
            else:
                cursor.execute(sql.SQL("SELECT count(*) ") + predicate, (subject,))
                row = cursor.fetchone()
                assert row is not None
                current = int(row[0])
            if expected is None:
                return current
            count = _check_snapshot(current, expected)
            cursor.execute(sql.SQL("DELETE ") + predicate, (subject,))
            if cursor.rowcount != count:
                raise StoreError("Unexpected delete result.")
            return count
    except (psycopg.Error, ValueError) as exc:
        if isinstance(exc, StoreError):
            raise
        raise StoreError("PostgreSQL query failed or permission was denied.") from None


def _redis_snapshot(client: Any, key: str) -> _Snapshot:
    # Hash logical entries rather than Redis's version- and encoding-specific dump.
    kind = client.type(key)
    if kind == b"none":
        return _Snapshot(0, sha256(b"none").hexdigest())
    if kind == b"string":
        value = client.get(key)
        if value is None:
            raise StoreError("Snapshot changed.")
        return _Snapshot(1, _row_digest((kind, value)).hex())
    if kind == b"list":
        items = client.lrange(key, 0, -1)
        if not items:
            raise StoreError("Snapshot changed.")
        return _Snapshot(1, _row_digest((kind, _row_digest(items))).hex())
    entries: Iterable[Iterable[object]]
    if kind == b"hash":
        entries = client.hgetall(key).items()
    elif kind == b"set":
        entries = ((item,) for item in client.smembers(key))
    elif kind == b"zset":
        entries = client.zrange(key, 0, -1, withscores=True)
    else:
        raise StoreError("Unsupported Redis type for deletion.")
    content = _multiset(kind, (_row_digest(entry) for entry in entries))
    if not content.count:  # Key disappeared between TYPE and the read.
        raise StoreError("Snapshot changed.")
    return _Snapshot(1, content.digest)


def _redis_operation(
    store: Store, subject: str, expected: int | _Snapshot | None, bind: bool
) -> int | _Snapshot:
    try:
        import redis
    except ImportError:
        raise StoreError("Install the EraSeMap live extra to use Redis.") from None
    key = store.selector.replace("{subject}", subject)
    if urlsplit(store.location).query:
        raise StoreError("Use a Redis URL without query parameters.")
    try:
        with redis.Redis.from_url(
            store.location, socket_connect_timeout=3, socket_timeout=3
        ) as client:
            if expected is None:
                return _redis_snapshot(client, key) if bind else int(client.exists(key))
            with client.pipeline() as transaction:
                transaction.watch(key)
                current = (
                    _redis_snapshot(transaction, key) if bind else int(transaction.exists(key))
                )
                count = _check_snapshot(current, expected)
                transaction.multi()
                transaction.delete(key)
                deleted = int(transaction.execute()[0])
                if deleted != count:
                    raise StoreError("Unexpected delete result.")
                return deleted
    except (redis.RedisError, ValueError) as exc:
        if isinstance(exc, StoreError):
            raise
        raise StoreError("Redis query failed or permission was denied.") from None


def _operate(
    store: Store,
    subject: str,
    expected: int | _Snapshot | None = None,
    *,
    bind: bool = False,
) -> int | _Snapshot:
    if not store.location:
        raise StoreError("Connection environment variable is missing.")
    bind = bind or isinstance(expected, _Snapshot)
    if store.kind == "postgresql":
        return _postgres_operation(store, subject, expected, bind)
    if store.kind == "redis":
        return _redis_operation(store, subject, expected, bind)
    try:
        return _sqlite_operation(store, subject, expected, bind)
    except sqlite3.Error:
        raise StoreError("SQLite query failed or a write was rejected.") from None


def _inspect(
    stores: tuple[Store, ...], subject: str, snapshots: dict[Store, _Snapshot] | None
) -> dict[str, Any]:
    valid_subject(subject)
    results = []
    for store in stores:
        row: dict[str, Any] = {
            "name": store.name,
            "label": store.label or store.name,
            "preview_enabled": bool(store.preview_columns),
            "kind": store.kind,
            "scope": store.scope,
            "allow_delete": store.allow_delete,
            "count": None,
        }
        try:
            if snapshots is not None and store.allow_delete:
                snapshot = _operate(store, subject, bind=True)
                if not isinstance(snapshot, _Snapshot):
                    raise StoreError("Could not verify storage content.")
                snapshots[store] = snapshot
                row["count"] = snapshot.count
            else:
                row["count"] = _operate(store, subject)
        except StoreError as exc:
            row["error"] = str(exc)
        results.append(row)
    remaining = any(row["count"] not in (None, 0) for row in results)
    unavailable = any(row["count"] is None for row in results)
    status = (
        "PRESENT" if remaining else "UNVERIFIED" if unavailable else "ABSENT_IN_REGISTERED_STORES"
    )
    return {
        "subject": subject,
        "checked_at_utc": datetime.now(UTC).isoformat(),
        "status": status,
        "stores": results,
        "unavailable_stores": sum(row["count"] is None for row in results),
    }


def inspect(stores: tuple[Store, ...], subject: str) -> dict[str, Any]:
    return _inspect(stores, subject, None)


def _plan(stores: tuple[Store, ...], subject: str) -> tuple[dict[str, Any], dict[Store, _Snapshot]]:
    snapshots: dict[Store, _Snapshot] = {}
    report = _inspect(stores, subject, snapshots)
    # Keep the destination and content commitments private, even in the before report.
    mapping = [(*store.identity(), store.allow_delete, store.preview_columns) for store in stores]
    observations = {key: val for key, val in report.items() if key != "checked_at_utc"}
    report["plan_digest"] = commitment(
        {
            "domain": "erasemap-live-plan-v2",
            "scope": mapping,
            "observations": observations,
            "content": {store.name: snap.digest for store, snap in snapshots.items()},
        }
    )
    return report, snapshots


def prepare(stores: tuple[Store, ...], subject: str) -> dict[str, Any]:
    return _plan(stores, subject)[0]


def review(stores: tuple[Store, ...], subject: str) -> dict[str, Any]:
    """Show only allowed fields from the same logical snapshot as the approval."""
    report, snapshots = _plan(stores, subject)
    if report["unavailable_stores"]:
        return report
    examples = []
    for store, snapshot in snapshots.items():
        if store.kind == "sqlite" and store.preview_columns and snapshot.count:
            examples.append(
                dict(name=store.name, **preview(stores, subject, store.name, expected=snapshot))
            )
    return dict(**report, examples=examples)


def execute(stores: tuple[Store, ...], subject: str, expected_digest: str) -> dict[str, Any]:
    before, snapshots = _plan(stores, subject)
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", expected_digest) or not compare_digest(
        before["plan_digest"], expected_digest
    ):
        raise StoreError("Plan changed. Inspect the current data and prepare a new plan.")
    if before["unavailable_stores"]:
        raise StoreError("Resolve unavailable stores before executing.")
    changes: list[dict[str, Any]] = []
    for store in sorted(stores, key=lambda item: item.kind == "redis"):
        if not store.allow_delete or not snapshots[store].count:
            continue
        try:
            removed = _operate(store, subject, snapshots[store])
            changes.append({"name": store.name, "deleted": removed})
        except StoreError as exc:
            changes.append({"name": store.name, "error": str(exc)})
            break
    after = inspect(stores, subject)
    return {"before": before, "changes": changes, "after": after}
