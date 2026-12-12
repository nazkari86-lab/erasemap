"""Prepared SQL comparison for the fixed synthetic operator task."""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

SQL = """
DELETE FROM records WHERE subject_id = :target;
DELETE FROM projection WHERE subject_id = :target;
DELETE FROM managed_snapshot WHERE subject_id = :target;
"""
STORES = ("records", "projection", "managed_snapshot")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read(db, table, subject, operator):
    return db.execute(
        f"SELECT subject_id, record_id, payload, revision FROM {table} "
        f"WHERE subject_id {operator} ? ORDER BY subject_id, record_id",
        (subject,),
    ).fetchall()


def check(backup, expected_sha, target, restored_file=None):
    if digest(backup) != expected_sha:
        return {"verdict": "UNVERIFIED", "reason": "archive_digest_mismatch"}
    with closing(sqlite3.connect(backup.resolve().as_uri() + "?mode=ro", uri=True)) as source:
        if restored_file is not None:
            uri = restored_file.resolve().as_uri() + "?mode=ro"
            with closing(sqlite3.connect(uri, uri=True)) as restored:
                return compare(source, restored, expected_sha, target)
        with closing(sqlite3.connect(":memory:")) as restored:
            source.backup(restored)
            restored.execute("BEGIN")
            for statement in SQL.strip().split(";"):
                if statement.strip():
                    restored.execute(statement, {"target": target})
            return compare(source, restored, expected_sha, target)


def compare(source, restored, expected_sha, target):
    counts = {}
    for table in STORES:
        expected = read(source, table, target, "!=")
        actual = read(restored, table, target, "!=")
        counts[table] = {
            "ordinary_returned": len(read(source, table, target, "=")),
            "after_sql": len(read(restored, table, target, "=")),
            "retained_expected": len(expected),
            "retained_exact": len(set(expected) & set(actual)),
            "retained_unexpected": len(set(actual) - set(expected)),
        }
    correct = all(
        not row["after_sql"]
        and not row["retained_unexpected"]
        and row["retained_exact"] == row["retained_expected"]
        for row in counts.values()
    )
    positive = all(
        row["ordinary_returned"] and row["retained_expected"] for row in counts.values()
    )
    status = "PASS" if correct and positive else "UNVERIFIED" if correct else "FAIL"
    return {"verdict": status, "archive_sha256": expected_sha, "stores": counts}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("backup", type=Path)
    parser.add_argument("sha256")
    parser.add_argument("target")
    parser.add_argument("output", type=Path)
    parser.add_argument("--restored", type=Path, help="check a supplied restored copy read-only")
    args = parser.parse_args()
    if not args.backup.is_file():
        result = {"verdict": "UNVERIFIED", "reason": "archive_unavailable"}
    elif args.restored is not None and not args.restored.is_file():
        result = {"verdict": "UNVERIFIED", "reason": "restored_copy_unavailable"}
    else:
        result = check(args.backup, args.sha256, args.target, args.restored)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2)
    print(args.output, result["verdict"])


if __name__ == "__main__":
    main()
