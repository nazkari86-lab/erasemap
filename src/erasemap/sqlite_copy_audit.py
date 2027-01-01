"""Compare a subject's keys and configured fields in SQLite and an uploaded copy."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
from time import monotonic
from typing import BinaryIO, TypedDict

from erasemap.live_stores import Store, StoreError, _sqlite_predicate, valid_subject

_MAX_KEYS = 20_000
_PREVIEW = 20
_MAX_FIELD_BYTES = 16_384
_Key = int | str
_Value = int | float | str | bytes | None
_Schema = dict[str, tuple[str, int]]


class _ColumnComparison(TypedDict):
    column: str
    compared_count: int
    changed_count: int


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _affinity(declared: str, strict: bool) -> str:
    # SQLite checks these substrings in order, e.g. VARCHAR and TEXT are equivalent.
    name = declared.upper()
    if "INT" in name:
        return "INTEGER"
    if any(part in name for part in ("CHAR", "CLOB", "TEXT")):
        return "TEXT"
    # ANY suppresses numeric conversion only in STRICT tables.
    if not name or "BLOB" in name or (strict and name == "ANY"):
        return "BLOB"
    if any(part in name for part in ("REAL", "FLOA", "DOUB")):
        return "REAL"
    return "NUMERIC"


def _fingerprint(value: _Value) -> bytes:
    if isinstance(value, bytes):
        return sha256(b"b" + value).digest()
    if isinstance(value, str):
        return sha256(b"t" + value.encode("utf-8")).digest()
    if isinstance(value, float):
        return sha256(b"r" + pack(">d", value)).digest()
    if isinstance(value, int):
        return sha256(b"i" + pack(">q", value)).digest()
    return sha256(b"n").digest()


def _rows(
    path: Path, store: Store, subject: str, *, immutable: bool = False
) -> tuple[str, dict[_Key, tuple[bytes | None, ...]], _Schema]:
    uri = path.as_uri() + ("?mode=ro&immutable=1" if immutable else "?mode=ro")
    with closing(sqlite3.connect(uri, uri=True, timeout=3)) as db:
        db.execute("PRAGMA trusted_schema = OFF")
        db.execute("BEGIN")
        deadline = monotonic() + 5
        db.set_progress_handler(lambda: int(monotonic() > deadline), 1000)
        if immutable:
            # Reading the selected rows need not touch a truncated final page.
            page_size = db.execute("PRAGMA page_size").fetchone()[0]
            pages = db.execute("PRAGMA page_count").fetchone()[0]
            if path.stat().st_size != pages * page_size:
                raise StoreError("Размер файла не соответствует числу страниц SQLite.")
        predicate = _sqlite_predicate(db, replace(store, preview_columns=()))
        strict = db.execute(
            "SELECT strict FROM pragma_table_list WHERE schema = 'main' AND name = ?",
            (store.table,),
        ).fetchone()[0]
        fields = db.execute(
            "SELECT name, pk, type, hidden FROM pragma_table_xinfo(?)", (store.table,)
        ).fetchall()
        primary = [name for name, position, _, _ in fields if position > 0]
        if len(primary) != 1:
            raise StoreError("Для сравнения нужен первичный ключ из одного столбца.")
        key = primary[0]
        quoted = _quote(key)
        schema = {
            name: (_affinity(declared, strict), hidden) for name, _, declared, hidden in fields
        }
        db.create_function("erasemap_field_digest", 1, _fingerprint, deterministic=True)
        projections = [
            f"""CASE WHEN typeof({quoted}) = 'integer'
                OR (typeof({quoted}) = 'text' AND length({quoted}) BETWEEN 1 AND 128
                    AND instr({quoted}, char(0)) = 0)
                THEN {quoted} END"""
        ]
        for name in store.preview_columns:
            column = _quote(name)
            projections.append(
                "NULL" if name not in schema else
                f"CASE WHEN length(CAST({column} AS BLOB)) > {_MAX_FIELD_BYTES} THEN NULL "
                f"ELSE erasemap_field_digest({column}) END"
            )
        rows = db.execute(
            f"SELECT {', '.join(projections)} {predicate} LIMIT ?",
            (subject, _MAX_KEYS + 1),
        ).fetchall()
        if len(rows) > _MAX_KEYS:
            raise StoreError("Найдено больше 20 000 ключей. Полное сравнение не выполнено.")
        values = {row[0]: row[1:] for row in rows}
        if None in values or len(values) != len(rows):
            raise StoreError(
                "Нужны уникальные целые ключи или текстовые ключи длиной до 128 знаков."
            )
        return key, values, schema


def _sample(keys: set[_Key]) -> list[dict[str, str]]:
    return [
        {"type": "integer" if isinstance(key, int) else "text", "value": str(key)}
        for key in sorted(keys, key=lambda item: (isinstance(item, str), item))[:_PREVIEW]
    ]


def _compare_fields(
    working: dict[_Key, tuple[bytes | None, ...]],
    restored: dict[_Key, tuple[bytes | None, ...]],
    shared: set[_Key],
    columns: tuple[str, ...],
    working_schema: _Schema,
    copy_schema: _Schema,
) -> dict[str, object]:
    available = set(columns).intersection(working_schema, copy_schema)
    missing = set(columns) - available
    mismatches = sorted(c for c in available if working_schema[c] != copy_schema[c])
    changed: set[_Key] = set()
    unverified = 0
    per_column: list[_ColumnComparison] = [
        {"column": column, "compared_count": 0, "changed_count": 0} for column in columns
    ]
    for key in shared:
        complete = True
        for row, left, right in zip(per_column, working[key], restored[key], strict=True):
            if left is None or right is None:
                complete = False
                continue
            row["compared_count"] += 1
            if left != right:
                changed.add(key)
                row["changed_count"] += 1
        unverified += not complete
    return {
        # Keep reporting observed value changes even when the field declaration changed.
        "status": "PARTIAL" if missing or mismatches or unverified else "COMPARED",
        **({"schema_mismatches": mismatches} if mismatches else {}),
        "missing_columns": sorted(missing),
        "max_field_bytes": _MAX_FIELD_BYTES,
        "fully_compared_count": len(shared) - unverified,
        "unverified_count": unverified,
        "changed_count": len(changed),
        "changed_sample": _sample(changed),
        "columns": per_column,
    }


def compare_sqlite_copy(store: Store, subject: str, file: BinaryIO) -> dict[str, object]:
    valid_subject(subject)
    if store.kind != "sqlite":
        raise StoreError("Выберите подключённую таблицу SQLite.")
    with TemporaryDirectory(prefix="erasemap-sqlite-copy-") as directory:
        path = Path(directory) / "copy.sqlite"
        return compare_paths(store, subject, path, save_archive(file, path))


def save_archive(file: BinaryIO, path: Path) -> str:
    fingerprint = sha256()
    with path.open("xb") as output:
        header = file.read(100)
        if len(header) < 100 or not header.startswith(b"SQLite format 3\0"):
            raise StoreError("Выберите целый файл базы SQLite.")
        # WAL read/write versions cannot tell us whether committed frames were omitted.
        if 2 in header[18:20]:
            raise StoreError(
                "Файл SQLite в режиме WAL может не содержать последние изменения. "
                "Создайте отдельную копию командой VACUUM INTO в исходной базе."
            )
        output.write(header)
        fingerprint.update(header)
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            output.write(chunk)
            fingerprint.update(chunk)
    return fingerprint.hexdigest()


def compare_paths(store: Store, subject: str, path: Path, digest: str) -> dict[str, object]:
    try:
        primary, working, working_schema = _rows(Path(store.location), store, subject)
        copy_primary, restored, copy_schema = _rows(path, store, subject, immutable=True)
    except sqlite3.Error:
        raise StoreError("Ошибка чтения рабочей базы или выбранной копии SQLite.") from None
    if primary != copy_primary or working_schema[primary] != copy_schema[copy_primary]:
        raise StoreError("Первичный ключ рабочей таблицы и копии различается.")
    if working_schema[store.column] != copy_schema[store.column]:
        raise StoreError("Столбец идентификатора в рабочей таблице и копии различается.")

    returned, live_only = restored.keys() - working, working.keys() - restored
    shared = working.keys() & restored
    return {
        "subject": subject,
        "scope": "matched_sqlite_table_primary_keys",
        "store": store.label,
        "table": store.table,
        "subject_column": store.column,
        "primary_key": primary,
        "backup_sha256": digest,
        "working_count": len(working),
        "copy_count": len(restored),
        "shared_count": len(shared),
        "returned_count": len(returned),
        "working_only_count": len(live_only),
        "returned_sample": _sample(returned),
        "field_comparison": (
            _compare_fields(
                working, restored, shared, store.preview_columns, working_schema, copy_schema
            )
            if store.preview_columns
            else None
        ),
        "observed_at": datetime.now(UTC).isoformat(),
    }
