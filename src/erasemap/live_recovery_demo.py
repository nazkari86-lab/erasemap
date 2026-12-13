"""Replay documented SQLite archive copies in the isolated open-data demonstration."""

from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from shutil import rmtree
from tempfile import TemporaryDirectory, mkdtemp
from typing import Any

from erasemap.live_stores import Store, StoreError, execute, inspect, prepare
from erasemap.proof_bundle import commitment

ARCHIVES = {"world_bank": "population.sqlite", "recent_copy": "recent-copy.sqlite"}
PopulationRecord = tuple[str, int, int]


def _copy_checked(source: Path, destination: Path, expected: str) -> None:
    if any(Path(f"{source}{suffix}").exists() for suffix in ("-wal", "-journal", "-shm")):
        raise StoreError("The archive is not a standalone SQLite file.")
    data = source.read_bytes()
    if sha256(data).hexdigest() != expected:
        raise StoreError("Archive checksum mismatch.")
    with destination.open("xb") as stream:
        stream.write(data)
    with closing(sqlite3.connect(destination.as_uri() + "?mode=ro", uri=True)) as db:
        if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise StoreError("SQLite archive integrity check failed.")


def _rows(store: Store) -> list[tuple[Any, ...]]:
    with closing(sqlite3.connect(Path(store.location).as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA trusted_schema = OFF")
        return db.execute(f'SELECT "{store.column}", * FROM main."{store.table}"').fetchall()


class PopulationDemo:
    def __init__(self, archive_dir: Path, stores: tuple[Store, ...], root: Path) -> None:
        if {store.name for store in stores} != set(ARCHIVES) or any(
            store.kind != "sqlite" for store in stores
        ):
            raise StoreError("The population example requires the two prepared SQLite mappings.")
        self.root = root
        self.stores = stores
        self.archive_dir = archive_dir.resolve()
        manifest = json.loads((self.archive_dir / "archives.json").read_bytes())
        if (
            not isinstance(manifest, dict)
            or set(manifest) != set(ARCHIVES)
            or any(
                not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value)
                for value in manifest.values()
            )
        ):
            raise StoreError("Invalid archive inventory.")
        self.manifest = manifest
        self.completed: dict[str, dict[str, Any]] = {}
        first = mkdtemp(prefix="active-", dir=root)
        self.active = tuple(
            replace(store, location=str(Path(first) / ARCHIVES[store.name])) for store in stores
        )
        # Start from an isolated copy of the existing working inputs.
        for original, active in zip(stores, self.active, strict=True):
            destination = Path(active.location)
            with (
                closing(
                    sqlite3.connect(Path(original.location).as_uri() + "?mode=ro", uri=True)
                ) as source,
                closing(sqlite3.connect(destination)) as target,
            ):
                source.backup(target)

    def reset(self) -> None:
        replacement_dir = Path(mkdtemp(prefix="reset-", dir=self.root))
        replacement = tuple(
            replace(store, location=str(replacement_dir / ARCHIVES[store.name]))
            for store in self.stores
        )
        try:
            for store in replacement:
                _copy_checked(
                    self.archive_dir / ARCHIVES[store.name],
                    Path(store.location),
                    self.manifest[store.name],
                )
        except (OSError, sqlite3.Error, StoreError):
            rmtree(replacement_dir, ignore_errors=True)
            raise StoreError("Could not reset from the verified archives.") from None
        previous = Path(self.active[0].location).parent
        self.active = replacement
        self.completed.clear()
        rmtree(previous, ignore_errors=True)

    def delete(self, subject: str, digest: str) -> dict[str, Any]:
        result = execute(self.active, subject, digest)
        changed = any(row.get("deleted", 0) > 0 for row in result["changes"])
        if changed and result["after"]["status"] == "ABSENT_IN_REGISTERED_STORES":
            self.completed[subject] = result
        return result

    def population_comparison(
        self, subject: str
    ) -> tuple[list[PopulationRecord], list[PopulationRecord]]:
        """Read the verified source and remove the selected rows in a disposable copy."""
        with TemporaryDirectory(prefix="derived-", dir=self.root) as directory:
            filename = ARCHIVES["world_bank"]
            copy = Path(directory) / filename
            try:
                _copy_checked(self.archive_dir / filename, copy, self.manifest["world_bank"])
                with closing(sqlite3.connect(copy)) as db, db:
                    db.execute("PRAGMA trusted_schema = OFF")
                    query = """
                        SELECT country_code, year, population
                        FROM population ORDER BY country_code, year
                    """
                    before = db.execute(query).fetchall()
                    db.execute("DELETE FROM population WHERE country_code = ?", (subject,))
                    after = db.execute(query).fetchall()
            except (OSError, sqlite3.Error, StoreError):
                raise StoreError("Could not read the verified population archive.") from None
        if len(before) == len(after):
            raise StoreError("No population data for this country code.")
        if len(after) == 0:
            raise StoreError("Not enough retained data for the comparison.")
        return before, after

    def recover(self, subject: str, *, missing: bool = False) -> dict[str, Any]:
        if subject not in self.completed:
            raise StoreError("Delete this country in the current session before running recovery.")
        if inspect(self.active, subject)["status"] != "ABSENT_IN_REGISTERED_STORES":
            raise StoreError("The working stores no longer have zero rows for this country.")
        rows: list[dict[str, Any]] = []
        with TemporaryDirectory(prefix="replay-", dir=self.root) as tmp:
            for store in self.active:
                row: dict[str, Any] = {"label": store.label, "status": "UNVERIFIED"}
                if missing and store.name == "recent_copy":
                    row["reason"] = "Архив исключён для проверки неполного реестра."
                    rows.append(row)
                    continue
                try:
                    archive = self.archive_dir / ARCHIVES[store.name]
                    restored = Path(tmp) / ARCHIVES[store.name]
                    _copy_checked(archive, restored, self.manifest[store.name])
                    replica = replace(store, location=str(restored), allow_delete=True)
                    ordinary = _rows(replica)
                    ordinary_count = sum(str(record[0]) == subject for record in ordinary)
                    controls = []
                    for deleted in self.completed:
                        plan = prepare((replica,), deleted)
                        result = execute((replica,), deleted, plan["plan_digest"])
                        if result["after"]["status"] != "ABSENT_IN_REGISTERED_STORES":
                            raise StoreError("Could not replay the deletion journal.")
                        controls.append(deleted)
                    guarded = _rows(replica)
                    remaining_count = sum(str(record[0]) == subject for record in guarded)
                    expected = Counter(
                        record for record in ordinary if str(record[0]) not in controls
                    )
                    retained = Counter(
                        record for record in guarded if str(record[0]) not in controls
                    )
                    exact = retained == expected and all(
                        str(record[0]) not in controls for record in guarded
                    )
                    status = (
                        "FAIL"
                        if not exact or remaining_count
                        else "PASS"
                        if ordinary_count
                        else "UNVERIFIED"
                    )
                    row.update(
                        ordinary=ordinary_count,
                        protected=remaining_count,
                        retained=sum((expected & retained).values()),
                        expected=sum(expected.values()),
                        status=status,
                    )
                except (OSError, sqlite3.Error, StoreError):
                    row["reason"] = "Копия недоступна, изменилась или не прошла восстановление."
                rows.append(row)
        states = {row["status"] for row in rows}
        return {
            "subject": subject,
            "stores": rows,
            "verified": sum(row["status"] == "PASS" for row in rows),
            "registered": len(rows),
            "journal_entries": len(self.completed),
            "journal_digest": commitment(sorted(self.completed)),
            "status": "FAIL"
            if "FAIL" in states
            else "PASS"
            if states == {"PASS"}
            else "UNVERIFIED",
        }
