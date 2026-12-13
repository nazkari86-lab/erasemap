"""Create a reproducible example of restoring an older invoice value."""

from __future__ import annotations

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path


def create(output: Path) -> None:
    output.mkdir()
    with closing(sqlite3.connect(output / "working.sqlite")) as working:
        working.execute("CREATE TABLE invoices(id INTEGER PRIMARY KEY, owner TEXT, amount INTEGER)")
        working.executemany(
            "INSERT INTO invoices VALUES (?, ?, ?)",
            [(1, "KAZ", 10), (2, "KAZ", 20), (3, "KGZ", 30)],
        )
        working.commit()
        with closing(sqlite3.connect(output / "older.sqlite")) as snapshot:
            working.backup(snapshot)
        with working:
            working.execute("DELETE FROM invoices WHERE id = 2")
            working.execute("INSERT INTO invoices VALUES (4, 'KAZ', 40)")
            working.execute("UPDATE invoices SET amount = 15309 WHERE id = 1")
            working.execute("ALTER TABLE invoices ADD COLUMN later TEXT")
    config = {
        "stores": [
            {
                "name": "invoices",
                "kind": "sqlite",
                "path": "working.sqlite",
                "table": "invoices",
                "subject_column": "owner",
                "label": "Рабочая база",
                "preview_columns": ["amount", "later"],
            }
        ],
    }
    (output / "stores.json").write_text(
        json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New directory for the example")
    args = parser.parse_args()
    create(args.output)
