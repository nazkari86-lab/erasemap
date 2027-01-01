"""Run the actual deletion code only on disposable copies of two SQLite databases."""

import hashlib
import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from erasemap.live_stores import StoreError, _row_digest, execute, prepare, valid_subject
from erasemap.sqlite_copy_audit import compare_paths, save_archive


def _control(conn, store, subject, *, bounded):
    # Include NULL and non-text/non-integer IDs in the protected population.
    c = f'"{store.column}"'
    where = f"typeof({c}) NOT IN ('text','integer') OR CAST({c} AS TEXT) COLLATE BINARY <> ?"
    cursor = conn.execute(f'SELECT * FROM main."{store.table}" WHERE ' + where, (subject,))
    # Rows may be reordered by a deletion. The panel caps the number of fingerprints.
    digests = []
    for row in cursor:
        if bounded and len(digests) >= 500_000:
            raise StoreError("Для репетиции выберите таблицу до 500 000 остальных строк.")
        digests.append(_row_digest(row))
    digests.sort()
    digest = hashlib.sha256()
    for value in digests:
        digest.update(value)
    return len(digests), digest.digest()


def _copy_working(source, path, *, bounded=False):
    uri = source.resolve().as_uri() + "?mode=ro"
    with (
        closing(sqlite3.connect(uri, uri=True, timeout=3)) as db,
        closing(sqlite3.connect(path)) as temp,
    ):
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        if not bounded:
            db.backup(temp)
            return
        page_size = db.execute("PRAGMA page_size").fetchone()[0]
        deadline = monotonic() + 15

        def limit(status, remaining, pages):
            if pages * page_size > 256 * 1024**2 or monotonic() > deadline:
                raise StoreError("Для репетиции выберите меньшую базу или повторите позже.")

        db.backup(temp, pages=128, progress=limit)


def _trial(path, store, subject, *, bounded=False):
    # Reject even read-only triggers before executing SQL from a disposable schema.
    # An authorizer that blocks writes alone cannot bound work inside SELECT triggers.
    with closing(sqlite3.connect(path)) as check:
        check.execute("PRAGMA trusted_schema=OFF")
        if check.execute(
            "SELECT 1 FROM main.sqlite_schema WHERE type='trigger' "
            "AND tbl_name = ? COLLATE NOCASE LIMIT 1",
            (store.table,),
        ).fetchone():
            raise StoreError("Репетиция для таблиц с триггерами не поддерживается.")
    disposable = replace(store, location=str(path), allow_delete=True)
    plan = prepare((disposable,), subject)
    if plan["unavailable_stores"]:
        raise StoreError("Не удалось прочитать временную таблицу.")
    with closing(sqlite3.connect(path)) as temp:
        temp.execute("PRAGMA trusted_schema=OFF")
        if bounded:
            deadline = monotonic() + 30
            temp.set_progress_handler(lambda: int(monotonic() > deadline), 1000)
        control = _control(temp, store, subject, bounded=bounded)
        r = execute((disposable,), subject, plan["plan_digest"])
        unchanged = control == _control(temp, store, subject, bounded=bounded)
    before = plan["stores"][0]["count"]
    after = r["after"]["stores"][0]["count"]
    if (
        not unchanged
        or after != 0
        or any("error" in c for c in r["changes"])
        or sum(c.get("deleted", 0) for c in r["changes"]) != before
    ):
        raise StoreError("Удаление не подтверждено. Проверьте ограничения и триггеры таблицы.")
    return dict(before=before, after=after, other_rows=control[0], others_unchanged=unchanged)


def rehearse_paths(store, archive, subject):
    """CLI rehearsal of operator-selected SQLite sources, including tables without keys."""
    with TemporaryDirectory(prefix="erasemap-pilot-") as directory:
        work = Path(directory)
        _copy_working(Path(store.location), work / "work.db")
        _copy_working(archive, work / "old.db")
        live = _trial(work / "work.db", store, subject)
        backup = _trial(work / "old.db", store, subject)
        return dict(
            scope="two_disposable_sqlite_copies_one_table",
            working=live,
            archive=backup,
            result="ARCHIVE_HAS_ROWS" if backup["before"] else "NO_ARCHIVE_ROWS_OBSERVED",
        )


def rehearse_upload(store, subject, file):
    """Validate an uploaded standalone archive and pin both inputs before any trial."""
    valid_subject(subject)
    if store.kind != "sqlite":
        raise StoreError("Выберите таблицу SQLite.")
    with TemporaryDirectory(prefix="erasemap-trial-") as directory:
        root = Path(directory)
        live, old = root / "work.db", root / "archive.db"
        try:
            digest = save_archive(file, old)
            _copy_working(Path(store.location), live, bounded=True)
            comparison = compare_paths(replace(store, location=str(live)), subject, old, digest)
            if (comparison["field_comparison"] or {}).get("status") == "PARTIAL":
                raise StoreError("Сначала проверьте совместимость полей через сравнение с копией.")
            working = _trial(live, store, subject, bounded=True)
            archive = _trial(old, store, subject, bounded=True)
        except (OSError, sqlite3.Error, OverflowError):
            raise StoreError("Не удалось подготовить или проверить временные базы.") from None
        if (working["before"], archive["before"]) != (
            comparison["working_count"],
            comparison["copy_count"],
        ):
            raise StoreError("Число записей изменилось во время репетиции.")
        return dict(
            scope="disposable_sqlite_rehearsal",
            working=working,
            archive=archive,
            returned_count=comparison["returned_count"],
            store=store.label or store.name,
            backup_sha256=digest,
            observed_at=comparison["observed_at"],
        )
