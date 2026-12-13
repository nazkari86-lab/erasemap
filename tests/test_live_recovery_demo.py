from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from hashlib import sha256
from pathlib import Path

import pytest

from erasemap.live_recovery_demo import ARCHIVES, PopulationDemo
from erasemap.live_stores import Store, StoreError, inspect, prepare
from erasemap.recovery_comparison import sqlite_comparison


def test_panel_comparison_replays_four_sqlite_cases() -> None:
    evidence = json.loads(Path("benchmark/results/recovery-comparators-v1.json").read_text())
    expected = [row for row in evidence["trials"] if row["family"] == "sqlite"]
    first = json.loads(json.dumps(sqlite_comparison()))
    assert first["trials"] == expected
    assert len(expected) == 4
    assert json.loads(json.dumps(sqlite_comparison())) == first


def test_open_data_recovery_replays_all_deletions_and_preserves_inputs(tmp_path: Path) -> None:
    records = [("KAZ", 2023, 11), ("KAZ", 2024, 12), ("KGZ", 2024, 20), ("UZB", 2024, 30)]
    stores = []
    manifest = {}
    for name, filename in ARCHIVES.items():
        archive = tmp_path / filename
        with closing(sqlite3.connect(archive)) as db, db:
            db.execute("CREATE TABLE population (country TEXT, year INTEGER, value INTEGER)")
            db.executemany("INSERT INTO population VALUES (?, ?, ?)", records)
        manifest[name] = sha256(archive.read_bytes()).hexdigest()
        stores.append(Store(name, "sqlite", str(archive), "population", "country", "", True, name))
    (tmp_path / "archives.json").write_text(json.dumps(manifest))
    session = tmp_path / "session"
    session.mkdir()
    demo = PopulationDemo(tmp_path, tuple(stores), session)
    for subject in ("KAZ", "KGZ"):
        receipt = prepare(demo.active, subject)
        demo.delete(subject, receipt["plan_digest"])
    report = demo.recover("KAZ")
    assert report["status"] == "PASS"
    assert report["journal_entries"] == 2
    assert [row["ordinary"] for row in report["stores"]] == [2, 2]
    assert [row["protected"] for row in report["stores"]] == [0, 0]
    assert [row["retained"] for row in report["stores"]] == [1, 1]
    assert demo.recover("KAZ", missing=True)["verified"] == 1
    assert all(
        sha256((tmp_path / filename).read_bytes()).hexdigest() == manifest[name]
        for name, filename in ARCHIVES.items()
    )
    demo.reset()
    assert inspect(demo.active, "KAZ")["status"] == "PRESENT"
    with pytest.raises(StoreError, match="current session"):
        demo.recover("KAZ")
    assert len(list(session.iterdir())) == 1
