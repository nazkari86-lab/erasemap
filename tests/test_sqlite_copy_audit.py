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


def test_short_final_page_outside_selected_table_is_rejected(tmp_path: Path) -> None:
    live = tmp_path / "live.sqlite"
    with closing(sqlite3.connect(live)) as db:
        db.execute("PRAGMA page_size = 65536")
        db.execute("CREATE TABLE records(id INTEGER PRIMARY KEY, owner TEXT)")
        db.execute("CREATE TABLE other(data)")
    store = Store("working", "sqlite", str(live), "records", "owner", "", False)
    snapshot = live.read_bytes()
    assert compare_sqlite_copy(store, "KAZ", io.BytesIO(snapshot))["copy_count"] == 0
    with pytest.raises(StoreError, match="SQLite"):
        compare_sqlite_copy(store, "KAZ", io.BytesIO(snapshot[:-1]))


def test_wal_main_file_can_omit_committed_rows_but_standalone_export_works(tmp_path: Path) -> None:
    live, copy = tmp_path / "live.sqlite", tmp_path / "export.sqlite"
    store = Store("working", "sqlite", str(live), "records", "owner", "", False)
    with closing(sqlite3.connect(live)) as db:
        db.execute("CREATE TABLE records(id INTEGER PRIMARY KEY, owner TEXT)")
        assert db.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        db.execute("PRAGMA wal_autocheckpoint=0")
        before = live.read_bytes()
        db.execute("INSERT INTO records VALUES (1, 'KAZ')")
        db.commit()
        assert live.read_bytes() == before
        with pytest.raises(StoreError, match="WAL"):
            compare_sqlite_copy(store, "KAZ", io.BytesIO(before))
        db.execute("VACUUM INTO ?", (str(copy),))
        report = compare_sqlite_copy(store, "KAZ", io.BytesIO(copy.read_bytes()))
        assert report["working_count"] == report["copy_count"] == report["shared_count"] == 1


@pytest.mark.parametrize(
    ("key_type", "owner_type", "error"),
    [("TEXT", "TEXT", "Первичный ключ"), ("INTEGER", "REAL", "идентификатора")],
)
def test_incompatible_identity_columns_cannot_report_returns_or_absence(
    tmp_path: Path, key_type: str, owner_type: str, error: str
) -> None:
    live, copy = tmp_path / "live.sqlite", tmp_path / "copy.sqlite"
    with closing(sqlite3.connect(live)) as db:
        db.execute("CREATE TABLE records(id INTEGER PRIMARY KEY, owner TEXT)")
        db.execute("INSERT INTO records VALUES (1, '7')")
        db.commit()
    with closing(sqlite3.connect(copy)) as db:
        db.execute(f"CREATE TABLE records(id {key_type} PRIMARY KEY, owner {owner_type})")
        db.execute("INSERT INTO records VALUES (1, '7')")
        db.commit()
    store = Store("working", "sqlite", str(live), "records", "owner", "", False)
    with pytest.raises(StoreError, match=error):
        compare_sqlite_copy(store, "7", io.BytesIO(copy.read_bytes()))


def test_strict_any_preserves_text_keys_that_ordinary_any_converts(tmp_path: Path) -> None:
    live, copy = tmp_path / "live.sqlite", tmp_path / "copy.sqlite"
    for path, mode in ((live, " STRICT"), (copy, "")):
        with closing(sqlite3.connect(path)) as db:
            db.execute(f"CREATE TABLE records(id ANY PRIMARY KEY, owner TEXT){mode}")
            db.execute("INSERT INTO records VALUES ('007', 'KAZ')")
            db.commit()
    store = Store("working", "sqlite", str(live), "records", "owner", "", False)
    with pytest.raises(StoreError, match="Первичный ключ"):
        compare_sqlite_copy(store, "KAZ", io.BytesIO(copy.read_bytes()))


def test_field_schema_drift_preserves_value_evidence_and_equivalent_types(tmp_path: Path) -> None:
    live, copy = tmp_path / "live.sqlite", tmp_path / "copy.sqlite"
    with closing(sqlite3.connect(live)) as db:
        db.execute("CREATE TABLE records(id INTEGER PRIMARY KEY, owner TEXT, memo TEXT, n INT)")
        db.execute("INSERT INTO records VALUES (1, 'KAZ', 'new', 3)")
        db.commit()
    with closing(sqlite3.connect(copy)) as db:
        db.execute(
            "CREATE TABLE records(n INTEGER, memo BLOB, owner VARCHAR(8), id INT PRIMARY KEY)"
        )
        db.execute("INSERT INTO records VALUES (3, 'old', 'KAZ', 1)")
        db.commit()
    store = Store(
        "working", "sqlite", str(live), "records", "owner", "", False, preview_columns=("memo", "n")
    )
    snapshot = copy.read_bytes()
    report = compare_sqlite_copy(store, "KAZ", io.BytesIO(snapshot))
    assert report["shared_count"] == 1
    fields = report["field_comparison"]
    assert fields["status"] == "PARTIAL"
    assert fields["schema_mismatches"] == ["memo"]
    assert fields["missing_columns"] == []
    assert fields["changed_count"] == 1
    assert fields["columns"][0] == {"column": "memo", "compared_count": 1, "changed_count": 1}
    compatible = replace(store, preview_columns=("n",))
    fields = compare_sqlite_copy(compatible, "KAZ", io.BytesIO(snapshot))["field_comparison"]
    assert fields["status"] == "COMPARED"
    assert fields["changed_count"] == 0
