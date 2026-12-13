from __future__ import annotations

import io
import sqlite3
from contextlib import closing
from dataclasses import replace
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
    assert report["field_comparison"] is None
    assert live.read_bytes() == before
    with pytest.raises(StoreError, match="SQLite"):
        compare_sqlite_copy(store, "KAZ", io.BytesIO(b"invalid file"))


def test_same_keys_can_restore_different_values_and_partial_fields(tmp_path: Path) -> None:
    live, copy = tmp_path / "live.sqlite", tmp_path / "copy.sqlite"
    with closing(sqlite3.connect(live)) as db:
        db.execute("CREATE TABLE records(id INTEGER PRIMARY KEY, owner TEXT, value, note)")
        db.executemany(
            "INSERT INTO records VALUES (?, ?, ?, ?)",
            [
                (1, "KAZ", 7, None),
                (2, "KAZ", b"old", "unchanged"),
                (3, "KAZ", "x" * 16385, "old memo"),
                (4, "KGZ", b"old", None),
                (5, "KAZ", None, None),
            ],
        )
        db.commit()
        with closing(sqlite3.connect(copy)) as backup:
            db.backup(backup)
        db.execute("UPDATE records SET value = '7' WHERE id = 1")
        db.execute("UPDATE records SET value = ? WHERE id IN (2, 4)", (b"new",))
        db.execute("UPDATE records SET note = 'a new memo' WHERE id = 3")
        db.execute("ALTER TABLE records ADD COLUMN created_later")
        db.commit()
    store = Store(
        "working", "sqlite", str(live), "records", "owner", "", False, "Working",
        ("value", "note"),
    )
    snapshot = copy.read_bytes()
    before = live.read_bytes()
    report = compare_sqlite_copy(store, "KAZ", io.BytesIO(snapshot))
    assert report["shared_count"] == 4
    assert report["returned_count"] == report["working_only_count"] == 0
    assert report["field_comparison"] == {
        "status": "PARTIAL",
        "missing_columns": [],
        "max_field_bytes": 16384,
        "fully_compared_count": 3,
        "unverified_count": 1,
        "changed_count": 3,
        "changed_sample": [{"type": "integer", "value": str(n)} for n in (1, 2, 3)],
        "columns": [
            {"column": "value", "compared_count": 3, "changed_count": 2},
            {"column": "note", "compared_count": 4, "changed_count": 1},
        ],
    }
    assert "memo" not in repr(report) and live.read_bytes() == before

    missing = replace(store, preview_columns=("note", "created_later"))
    report = compare_sqlite_copy(missing, "KAZ", io.BytesIO(snapshot))
    assert report["field_comparison"] == {
        "status": "PARTIAL",
        "missing_columns": ["created_later"],
        "max_field_bytes": 16384,
        "fully_compared_count": 0,
        "unverified_count": 4,
        "changed_count": 1,
        "changed_sample": [{"type": "integer", "value": "3"}],
        "columns": [
            {"column": "note", "compared_count": 4, "changed_count": 1},
            {"column": "created_later", "compared_count": 0, "changed_count": 0},
        ],
    }
