"""Compare a subject's primary keys in a registered SQLite table and its uploaded copy."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from typing import BinaryIO

from erasemap.live_stores import Store, StoreError, _sqlite_predicate, valid_subject

_MAX_KEYS = 20_000
_PREVIEW = 20


def _keys(
    path: Path, store: Store, subject: str, *, immutable: bool = False
) -> tuple[str, set[int | str]]:
    uri = path.as_uri() + ("?mode=ro&immutable=1" if immutable else "?mode=ro")
    with closing(sqlite3.connect(uri, uri=True, timeout=3)) as db:
        db.execute("PRAGMA trusted_schema = OFF")
        deadline = monotonic() + 5
        db.set_progress_handler(lambda: int(monotonic() > deadline), 1000)
        predicate = _sqlite_predicate(db, store)
        primary = db.execute(
            "SELECT name FROM pragma_table_xinfo(?) WHERE pk > 0 ORDER BY pk", (store.table,)
        ).fetchall()
        if len(primary) != 1:
            raise StoreError("Для сравнения нужен первичный ключ из одного столбца.")
        key = primary[0][0]
        quoted = '"' + key.replace('"', '""') + '"'
        # Avoid copying long keys from SQLite. A null result fails the comparison below.
        rows = db.execute(
            f"""SELECT CASE WHEN typeof({quoted}) = 'integer'
                OR (typeof({quoted}) = 'text' AND length({quoted}) BETWEEN 1 AND 128)
                THEN {quoted} END {predicate} LIMIT ?""",
            (subject, _MAX_KEYS + 1),
        ).fetchall()
        if len(rows) > _MAX_KEYS:
            raise StoreError("Найдено больше 20 000 ключей. Полное сравнение не выполнено.")
        values = {row[0] for row in rows}
        if None in values or len(values) != len(rows):
            raise StoreError(
                "Нужны уникальные целые ключи или текстовые ключи длиной до 128 знаков."
            )
        return key, values


def compare_sqlite_copy(store: Store, subject: str, file: BinaryIO) -> dict[str, object]:
    valid_subject(subject)
    if store.kind != "sqlite":
        raise StoreError("Выберите подключённую таблицу SQLite.")
    fingerprint = sha256()
    with TemporaryDirectory(prefix="erasemap-sqlite-copy-") as directory:
        path = Path(directory) / "copy.sqlite"
        with path.open("xb") as output:
            header = file.read(100)
            if len(header) < 100 or not header.startswith(b"SQLite format 3\0"):
                raise StoreError("Выберите целый файл базы SQLite.")
            output.write(header)
            fingerprint.update(header)
            for chunk in iter(lambda: file.read(1024 * 1024), b""):
                output.write(chunk)
                fingerprint.update(chunk)
        try:
            primary, working = _keys(Path(store.location), store, subject)
            copy_primary, restored = _keys(path, store, subject, immutable=True)
        except sqlite3.Error:
            raise StoreError("Ошибка чтения рабочей базы или выбранной копии SQLite.") from None
    if primary != copy_primary:
        raise StoreError("Первичный ключ рабочей таблицы и копии различается.")

    returned, live_only = restored - working, working - restored
    return {
        "subject": subject,
        "scope": "matched_sqlite_table_primary_keys",
        "store": store.label,
        "table": store.table,
        "subject_column": store.column,
        "primary_key": primary,
        "backup_sha256": fingerprint.hexdigest(),
        "working_count": len(working),
        "copy_count": len(restored),
        "shared_count": len(working & restored),
        "returned_count": len(returned),
        "working_only_count": len(live_only),
        "returned_sample": [
            {"type": "integer" if isinstance(key, int) else "text", "value": str(key)}
            for key in sorted(returned, key=lambda item: (isinstance(item, str), item))[:_PREVIEW]
        ],
        "observed_at": datetime.now(UTC).isoformat(),
    }
