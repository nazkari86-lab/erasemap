"""Rehearse a point-in-time restore and snapshot replay in disposable storage."""

from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import cast

from erasemap.backup_inventory import BackupEntry, load_backup_inventory
from erasemap.workspace import (
    _STORES,
    LocalErasureWorkspace,
    WorkspaceError,
    _check_integrity,
    _copy_backup_bytes,
    _executed_ledger,
    _file_identity,
    _file_revision,
    _Plan,
    _regular_file_stat,
    _restore_staged_database,
    _staged_database,
    _transaction,
    _workspace_id,
)

# Model replay from the old backup alone. A primary row takes precedence over
# an older snapshot. Replay refreshes only projections with a snapshot entry.
_SNAPSHOT_ROWS = """
    SELECT s.subject_id, s.record_id, coalesce(r.payload, s.payload) AS payload,
           coalesce(r.revision, s.revision) AS revision
    FROM old.managed_snapshot s LEFT JOIN old.records r USING (subject_id, record_id)
"""
_EXPECTED = {
    "records": """
        SELECT * FROM old.records UNION ALL
        SELECT s.* FROM old.managed_snapshot s WHERE NOT EXISTS (
            SELECT 1 FROM old.records r
            WHERE r.subject_id = s.subject_id AND r.record_id = s.record_id)
    """,
    "projection": f"""
        SELECT p.* FROM old.projection p WHERE NOT EXISTS (
            SELECT 1 FROM old.managed_snapshot s
            WHERE s.subject_id = p.subject_id AND s.record_id = p.record_id)
        UNION ALL {_SNAPSHOT_ROWS}
    """,
    "managed_snapshot": "SELECT * FROM old.managed_snapshot",
}


def _capture_ledger(
    live: Path, identity: tuple[int, int], staged: Path
) -> tuple[str, dict[str, _Plan]]:
    # Opening even a *read-only* SQLite connection on the live path can create
    # WAL/SHM files. Copy a stable generation and let SQLite rebuild any WAL
    # index in private. A concurrent write during capture invalidates this run.
    wal = Path(f"{live}-wal")
    journal = Path(f"{live}-journal")
    if os.path.lexists(journal):
        raise WorkspaceError("Rehearsal requires a workspace without a rollback journal.")
    sources = {live: staged}
    if os.path.lexists(wal):
        sources[wal] = Path(f"{staged}-wal")
    revisions = {path: _file_revision(_regular_file_stat(path)) for path in sources}
    changed = "The live workspace changed during rehearsal capture. Retry with a stable input."
    if revisions[live][:2] != identity:
        raise WorkspaceError(changed)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    for path, destination in sources.items():
        with os.fdopen(os.open(path, flags), "rb") as source:
            revision = revisions[path]
            if _file_revision(os.fstat(source.fileno())) != revision:
                raise WorkspaceError(changed)
            fd = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "wb") as output:
                remaining = revision[2]
                while remaining:
                    chunk = source.read(min(1024 * 1024, remaining))
                    if not chunk:
                        raise WorkspaceError(changed)
                    output.write(chunk)
                    remaining -= len(chunk)
    if (
        os.path.lexists(journal)
        or os.path.lexists(wal) != (wal in sources)
        or any(_file_revision(_regular_file_stat(p)) != r for p, r in revisions.items())
    ):
        raise WorkspaceError(changed)
    with closing(sqlite3.connect(f"{staged.as_uri()}?mode=rw", uri=True)) as db:
        db.execute("PRAGMA trusted_schema = OFF")
        db.execute("BEGIN")
        workspace_id = _workspace_id(db)
        _check_integrity(db)
        return workspace_id, _executed_ledger(db, workspace_id)


def _store_counts(db: sqlite3.Connection, store: str) -> dict[str, int]:
    # Compare composite keys and both stored values. Counting unexpected keys
    # separately catches a new row even when every expected row still exists.
    expected, matched_keys, exact = db.execute(
        f"""WITH expected AS ({_EXPECTED[store]})
            SELECT count(*), count(g.record_id),
                   count(CASE WHEN e.payload = g.payload AND e.revision = g.revision THEN 1 END)
            FROM expected e LEFT JOIN guarded.{store} g USING (subject_id, record_id)
            WHERE e.subject_id NOT IN (SELECT subject_id FROM targets)"""
    ).fetchone()
    unguarded_targets = db.execute(
        f"SELECT count(*) FROM old.{store} WHERE subject_id IN (SELECT subject_id FROM targets)"
    ).fetchone()[0]
    guarded_total, guarded_targets = db.execute(
        f"""SELECT count(*), count(t.subject_id)
            FROM guarded.{store} g LEFT JOIN targets t USING (subject_id)"""
    ).fetchone()
    return {
        "unguarded_target_rows": unguarded_targets,
        "guarded_target_rows": guarded_targets,
        "retained_expected": expected,
        "retained_exact": exact,
        "retained_unexpected": guarded_total - guarded_targets - matched_keys,
    }


def _compare(
    old: Path,
    guarded: Path,
    workspace_id: str,
    ledger: dict[str, _Plan],
    selected: _Plan | None,
) -> dict[str, object]:
    with _transaction(guarded, write=False, immutable=True) as after:
        _check_integrity(after)
        if _workspace_id(after) != workspace_id:
            raise WorkspaceError("The replayed workspace identity has changed.")
        observed = _executed_ledger(after, workspace_id)
    mismatches = sum(ledger.get(k) != observed.get(k) for k in ledger.keys() | observed.keys())
    with closing(sqlite3.connect(":memory:", uri=True)) as db:
        db.execute("PRAGMA trusted_schema = OFF")
        db.execute("PRAGMA temp_store = MEMORY")
        db.execute("ATTACH DATABASE ? AS old", (f"{old.as_uri()}?mode=ro&immutable=1",))
        db.execute("ATTACH DATABASE ? AS guarded", (f"{guarded.as_uri()}?mode=ro&immutable=1",))
        db.execute("CREATE TABLE targets (subject_id TEXT PRIMARY KEY) WITHOUT ROWID")
        db.executemany("INSERT INTO targets VALUES (?)", ((subject,) for subject in ledger))
        exposure = " OR ".join(
            f"EXISTS (SELECT 1 FROM old.{store} s WHERE s.subject_id = t.subject_id)"
            for store in _STORES
        )
        exposed = db.execute(f"SELECT count(*) FROM targets t WHERE {exposure}").fetchone()[0]
        stores = {store: _store_counts(db, store) for store in _STORES}
        selected_stores = {}
        if selected is not None:
            for store, counts in stores.items():
                row = dict(counts)
                for schema, key in (
                    ("old", "unguarded_target_rows"),
                    ("guarded", "guarded_target_rows"),
                ):
                    row[key] = db.execute(
                        f"SELECT count(*) FROM {schema}.{store} WHERE subject_id = ?",
                        (selected.subject_id,),
                    ).fetchone()[0]
                selected_stores[store] = row
    verdict = "PASS"
    if mismatches or any(
        row["guarded_target_rows"]
        or row["retained_unexpected"]
        or row["retained_exact"] != row["retained_expected"]
        for row in stores.values()
    ):
        verdict = "FAIL"
    elif exposed == 0 or not any(row["retained_expected"] for row in stores.values()):
        verdict = "INCONCLUSIVE"
    report: dict[str, object] = {
        "verdict": verdict,
        "tombstoned_subjects": len(ledger),
        "unguarded_exposed_subjects": exposed,
        "ledger_mismatches": mismatches,
        "stores": stores,
    }
    if selected is not None:
        exercised = any(row["unguarded_target_rows"] for row in selected_stores.values())
        report["selected_plan"] = {"exercised": exercised, "stores": selected_stores}
        if verdict == "PASS" and not exercised:
            report["verdict"] = "INCONCLUSIVE"
    return report


def _captured_plan(ledger: dict[str, _Plan], plan_id: str | None) -> _Plan | None:
    if plan_id is None:
        return None
    for plan in ledger.values():
        if plan.plan_id == plan_id:
            return plan
    raise WorkspaceError("The selected plan is missing from the captured deletion journal.")


def rehearse(
    live_path: Path, backup_path: Path, *, plan_id: str | None = None
) -> dict[str, object]:
    """Exercise the production restore and replay, returning only aggregate evidence."""
    live, backup = live_path.absolute(), backup_path.absolute()
    live_identity = _file_identity(live)
    backup_identity = _file_identity(backup)
    if backup_identity == live_identity:
        raise WorkspaceError("The backup must be separate from the live workspace.")
    try:
        with TemporaryDirectory(prefix=".erasemap-rehearsal-") as directory:
            old = Path(directory) / "old.sqlite"
            _copy_backup_bytes(backup, backup_identity, old)
            workspace_id, ledger = _capture_ledger(
                live, live_identity, Path(directory) / "authority.sqlite"
            )
            selected = _captured_plan(ledger, plan_id)
            with _staged_database(Path(directory) / "recovery.sqlite") as guarded:
                _restore_staged_database(old, _file_identity(old), guarded, workspace_id, ledger)
                LocalErasureWorkspace(guarded).replay()
                return _compare(old, guarded, workspace_id, ledger, selected)
    except (sqlite3.Error, OSError):
        raise WorkspaceError("The private recovery rehearsal could not be completed.") from None


def rehearse_inventory(
    live_path: Path, manifest_path: Path, *, plan_id: str | None = None
) -> dict[str, object]:
    """Rehearse every listed backup against one captured live deletion ledger."""
    live = live_path.absolute()
    manifest = manifest_path.absolute()
    entries = load_backup_inventory(manifest)
    live_identity = _file_identity(live)
    workspace_id: str
    ledger: dict[str, _Plan]

    reasons: dict[int, str] = {
        entry.input_index: entry.invalid_reason
        for entry in entries
        if entry.invalid_reason is not None
    }
    ids: dict[str, list[BackupEntry]] = {}
    for entry in entries:
        if entry.identifier_valid:
            ids.setdefault(entry.identifier, []).append(entry)
    for matches in ids.values():
        if len(matches) > 1:
            for entry in matches:
                reasons[entry.input_index] = "duplicate_id"

    identities: dict[tuple[int, int], list[BackupEntry]] = {}
    initial_identities: dict[int, tuple[int, int]] = {}
    for entry in entries:
        if entry.input_index in reasons:
            continue
        try:
            identity = _file_identity(entry.path)
        except (OSError, WorkspaceError):
            reasons[entry.input_index] = "unreadable"
            continue
        if identity == live_identity:
            reasons[entry.input_index] = "live_file_alias"
        else:
            identities.setdefault(identity, []).append(entry)
            initial_identities[entry.input_index] = identity
    for matches in identities.values():
        if len(matches) > 1:
            for entry in matches:
                reasons[entry.input_index] = "duplicate_file_alias"

    results: list[dict[str, object]] = []
    try:
        with TemporaryDirectory(prefix=".erasemap-inventory-") as directory:
            root = Path(directory)
            workspace_id, ledger = _capture_ledger(live, live_identity, root / "authority.sqlite")
            selected = _captured_plan(ledger, plan_id)
            for entry in entries:
                reason = reasons.get(entry.input_index)
                if reason is not None:
                    results.append(_inventory_result(entry, "UNVERIFIED", reason))
                    continue
                old = root / f"backup-{entry.input_index}.sqlite"
                try:
                    digest = _copy_backup_bytes(
                        entry.path, initial_identities[entry.input_index], old
                    )
                    if digest.removeprefix("sha256:") != entry.sha256:
                        results.append(_inventory_result(entry, "UNVERIFIED", "digest_mismatch"))
                        continue
                    with _staged_database(root / f"recovery-{entry.input_index}.sqlite") as guarded:
                        _restore_staged_database(
                            old, _file_identity(old), guarded, workspace_id, ledger
                        )
                        LocalErasureWorkspace(guarded).replay()
                        counts = _compare(old, guarded, workspace_id, ledger, selected)
                    verdict = str(counts["verdict"])
                    if verdict == "INCONCLUSIVE":
                        scope = counts.get("selected_plan")
                        reason = (
                            "selected_plan_not_exercised"
                            if isinstance(scope, dict) and scope["exercised"] is False
                            else "inconclusive"
                        )
                        results.append(_inventory_result(entry, "UNVERIFIED", reason, counts))
                    elif verdict == "FAIL":
                        results.append(_inventory_result(entry, "FAIL", "mismatch", counts))
                    else:
                        results.append(_inventory_result(entry, "PASS", "completed", counts))
                except (sqlite3.Error, OSError, WorkspaceError):
                    results.append(_inventory_result(entry, "UNVERIFIED", "unreadable"))
                finally:
                    old.unlink(missing_ok=True)
    except (sqlite3.Error, OSError):
        raise WorkspaceError("The private recovery inventory could not be completed.") from None

    results.sort(key=lambda item: (str(item["id"]), cast(int, item["_index"])))
    for item in results:
        item.pop("_index")
    mismatched = sum(item["verdict"] == "FAIL" for item in results)
    unverified = sum(item["verdict"] == "UNVERIFIED" for item in results)
    verified = sum(item["verdict"] == "PASS" for item in results)
    verdict = "FAIL" if mismatched else "UNVERIFIED" if unverified else "PASS"
    return {
        "verdict": verdict,
        "registered_backups": len(entries),
        "verified_backups": verified,
        "mismatched_backups": mismatched,
        "unverified_backups": unverified,
        "backups": results,
    }


def _inventory_result(
    entry: BackupEntry,
    verdict: str,
    reason: str,
    counts: dict[str, object] | None = None,
) -> dict[str, object]:
    aggregate = {}
    if counts is not None:
        aggregate = {
            key: counts[key]
            for key in (
                "tombstoned_subjects",
                "unguarded_exposed_subjects",
                "ledger_mismatches",
                "stores",
            )
        }
    if counts is not None and "selected_plan" in counts:
        aggregate["selected_plan"] = counts["selected_plan"]
    return {
        "id": entry.identifier,
        "verdict": verdict,
        "reason": reason,
        "counts": aggregate,
        "_index": entry.input_index,
    }
