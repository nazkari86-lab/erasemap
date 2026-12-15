"""Rehearse an erasure on two disposable SQLite copies. Never modify the sources."""

import argparse
import hashlib
import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from erasemap.live_stores import _row_digest, execute, load_stores, prepare, valid_subject


def _control(conn, store, subject):
    # Include NULL and non-text/non-integer IDs in the protected population.
    c = f'"{store.column}"'
    where = f"typeof({c}) NOT IN ('text','integer') OR CAST({c} AS TEXT) COLLATE BINARY <> ?"
    cursor = conn.execute(f'SELECT * FROM main."{store.table}" WHERE ' + where, (subject,))
    digests = sorted(_row_digest(r) for r in cursor)
    return len(digests), hashlib.sha256(b"".join(digests)).digest()


def _trial(source, path, store, subject):
    uri = source.resolve().as_uri() + "?mode=ro"
    with (
        closing(sqlite3.connect(uri, uri=True, timeout=3)) as db,
        closing(sqlite3.connect(path)) as temp,
    ):
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.backup(temp)
    disposable = replace(store, location=str(path), allow_delete=True)
    plan = prepare((disposable,), subject)
    if plan["unavailable_stores"]:
        raise ValueError("Cannot read the target table")
    with closing(sqlite3.connect(path)) as temp:
        temp.execute("PRAGMA trusted_schema=OFF")
        control = _control(temp, store, subject)
        r = execute((disposable,), subject, plan["plan_digest"])
        unchanged = control == _control(temp, store, subject)
    before = plan["stores"][0]["count"]
    after = r["after"]["stores"][0]["count"]
    if not unchanged or after != 0 or sum(c.get("deleted", 0) for c in r["changes"]) != before:
        raise ValueError("No confirmation: incomplete write or changed control rows")
    return dict(before=before, after=after, other_rows=control[0], others_unchanged=unchanged)


def run(config: Path, archive: Path, subject: str):
    valid_subject(subject)
    stores = load_stores(config)
    if len(stores) != 1 or stores[0].kind != "sqlite":
        raise ValueError("Configure one SQLite table")
    store = stores[0]
    src = Path(store.location)
    if src.samefile(archive):
        raise ValueError("Provide two distinct databases")
    with TemporaryDirectory(prefix="erasemap-pilot-") as work:
        live = _trial(src, Path(work) / "work.db", store, subject)
        backup = _trial(archive, Path(work) / "old.db", store, subject)
    return dict(
        scope="two_disposable_sqlite_copies_one_table",
        working=live,
        archive=backup,
        result="ARCHIVE_HAS_ROWS" if backup["before"] else "NO_ARCHIVE_ROWS_OBSERVED",
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("config", type=Path)
    p.add_argument("archive", type=Path)
    p.add_argument("subject")
    a = p.parse_args()
    print(json.dumps(run(a.config, a.archive, a.subject), indent=2))
