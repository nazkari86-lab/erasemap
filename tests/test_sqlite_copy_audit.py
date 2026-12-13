from __future__ import annotations

import io
import sqlite3
from contextlib import closing
from hashlib import sha256
from pathlib import Path

import pytest

from erasemap.live_stores import Store, StoreError
from erasemap.sqlite_copy_audit import compare_sqlite_copy


def test_sqlite_copy_compares_keys_even_when_subject_counts_match(tmp_path: Path) -> None:
    live, copy = tmp_path / "live.sqlite", tmp_path / "copy.sqlite"
    with closing(sqlite3.connect(live)) as db:
        db.execute('CREATE TABLE records("key" INTEGER PRIMARY KEY, owner TEXT)')
        db.executemany(
            "INSERT INTO records VALUES (?, ?)",
            [(1, "KAZ"), (9007199254740993, "KAZ"), (3, "KGZ")],
        )
        db.commit()
        with closing(sqlite3.connect(copy)) as backup:
            db.backup(backup)
        db.execute('DELETE FROM records WHERE "key" = 9007199254740993')
        db.execute("INSERT INTO records VALUES (4, 'KAZ')")
        db.commit()

    store = Store("working", "sqlite", str(live), "records", "owner", "", False, "Working")
    snapshot = copy.read_bytes()
    before = live.read_bytes()
    report = compare_sqlite_copy(store, "KAZ", io.BytesIO(snapshot))
    assert report["working_count"] == report["copy_count"] == 2
    assert report["returned_count"] == report["shared_count"] == report["working_only_count"] == 1
    assert report["returned_sample"] == [{"type": "integer", "value": "9007199254740993"}]
    assert report["backup_sha256"] == sha256(snapshot).hexdigest()
    assert live.read_bytes() == before
    with pytest.raises(StoreError, match="SQLite"):
        compare_sqlite_copy(store, "KAZ", io.BytesIO(b"invalid file"))
