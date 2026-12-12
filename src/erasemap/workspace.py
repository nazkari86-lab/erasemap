from __future__ import annotations

import hashlib
import os
import re
import secrets
import sqlite3
import stat
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import asdict, astuple, dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, cast

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from erasemap.open_transfer import PhysicalOutcome, decide_physical_outcome
from erasemap.proof_bundle import canonical_json, commitment
from erasemap.recovery_journal import (
    RecoveryJournal,
    RecoveryJournalError,
    check_recovery_journal,
    seal_recovery_journal,
)

_APPLICATION_ID = 0x45534D57
_BACKUP_APPLICATION_ID = 0x45534D42
_VERSION = 1
_PLAN_LIFETIME_SECONDS = 15 * 60
_SCOPE = (
    "This EraSeMap SQLite workspace covers live records, the local projection, "
    "and the managed recovery snapshot."
)
_REFERENCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
_TOKEN = re.compile(r"[0-9a-f]{32}")
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
_STORES = ("records", "projection", "managed_snapshot")
_SCHEMA = (
    *(
        f"""CREATE TABLE {store} (
        subject_id TEXT NOT NULL,
        record_id TEXT NOT NULL,
        payload TEXT NOT NULL,
        revision TEXT NOT NULL,
        PRIMARY KEY (subject_id, record_id)
    ) WITHOUT ROWID"""
        for store in _STORES
    ),
    """CREATE TABLE workspace_identity (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        token TEXT NOT NULL
    )""",
    """CREATE TABLE erasure_plans (
        plan_id TEXT PRIMARY KEY,
        subject_id TEXT NOT NULL,
        records INTEGER NOT NULL,
        projection INTEGER NOT NULL,
        managed_snapshot INTEGER NOT NULL,
        state_digest TEXT NOT NULL,
        plan_digest TEXT NOT NULL,
        created_at INTEGER NOT NULL,
        expires_at INTEGER NOT NULL CHECK (expires_at > created_at),
        approved_digest TEXT,
        approved_at INTEGER,
        executed_at INTEGER,
        CHECK ((approved_at IS NULL) = (approved_digest IS NULL)),
        CHECK (approved_at IS NULL OR (approved_at >= created_at AND approved_at < expires_at)),
        CHECK (executed_at IS NULL OR (approved_at IS NOT NULL AND
               executed_at >= approved_at AND executed_at < expires_at))
    ) WITHOUT ROWID""",
    """CREATE TABLE tombstones (
        subject_id TEXT PRIMARY KEY,
        plan_id TEXT NOT NULL REFERENCES erasure_plans (plan_id)
    ) WITHOUT ROWID""",
)
_RECOVERABLE = """NOT EXISTS (
    SELECT 1 FROM tombstones AS t WHERE t.subject_id = s.subject_id
)"""


class WorkspaceError(ValueError):
    """A rejected operation on the local erasure workspace."""


@dataclass(frozen=True)
class _Plan:
    plan_id: str
    subject_id: str
    records: int
    projection: int
    managed_snapshot: int
    state_digest: str
    plan_digest: str
    created_at: int
    expires_at: int
    approved_digest: str | None
    approved_at: int | None
    executed_at: int | None

    def counts(self) -> dict[str, int]:
        counts = (self.records, self.projection, self.managed_snapshot)
        return dict(zip(_STORES, counts, strict=True))

    def digest(self, workspace_id: str) -> str:
        return _plan_digest(
            workspace_id,
            self.plan_id,
            self.subject_id,
            self.counts(),
            self.state_digest,
            self.created_at,
            self.expires_at,
        )

    def response(self, now: int) -> dict[str, object]:
        state = "pending"
        if self.approved_at is not None:
            state = "approved"
        if self.executed_at is not None:
            state = "executed"
        return {
            "plan_id": self.plan_id,
            "subject_id": self.subject_id,
            "plan_digest": self.plan_digest,
            "state": state,
            "counts": self.counts(),
            "scope": _SCOPE,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "expired": self.executed_at is None and not self.created_at <= now < self.expires_at,
            "approved_at": self.approved_at,
            "executed_at": self.executed_at,
        }


def _plan_digest(
    workspace_id: str,
    plan_id: str,
    subject_id: str,
    counts: dict[str, int],
    state_digest: str,
    created_at: int,
    expires_at: int,
) -> str:
    return commitment(
        {
            "domain": "erasemap-workspace-plan-v1",
            "workspace_id": workspace_id,
            "plan_id": plan_id,
            "subject_id": subject_id,
            "counts": counts,
            "state_digest": state_digest,
            "scope": _SCOPE,
            "created_at": created_at,
            "expires_at": expires_at,
        }
    )


def _regular_file_stat(path: Path) -> os.stat_result:
    try:
        info = path.lstat()
    except OSError:
        raise WorkspaceError("The workspace database must be an existing regular file.") from None
    if not stat.S_ISREG(info.st_mode):
        raise WorkspaceError("The workspace database must be an existing regular file.")
    return info


def _file_identity(path: Path) -> tuple[int, int]:
    info = _regular_file_stat(path)
    return info.st_dev, info.st_ino


@contextmanager
def _transaction(
    path: Path, *, write: bool, immutable: bool = False
) -> Iterator[sqlite3.Connection]:
    options = "mode=ro&immutable=1" if immutable else "mode=rw"
    try:
        with closing(sqlite3.connect(f"{path.as_uri()}?{options}", uri=True, timeout=5)) as db, db:
            db.execute("PRAGMA trusted_schema = OFF")
            db.execute("PRAGMA foreign_keys = ON")
            if write:
                db.execute("PRAGMA secure_delete = ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
    except sqlite3.Error:
        raise WorkspaceError("The workspace database could not complete the operation.") from None


def _workspace_id(db: sqlite3.Connection, *, allow_backup: bool = False) -> str:
    application_ids = {(_APPLICATION_ID,)}
    if allow_backup:
        application_ids.add((_BACKUP_APPLICATION_ID,))
    tables = tuple(row[0] for row in db.execute("SELECT sql FROM main.sqlite_schema"))
    if (
        db.execute("PRAGMA application_id").fetchone() not in application_ids
        or db.execute("PRAGMA user_version").fetchone() != (_VERSION,)
        or len(tables) != len(_SCHEMA)
        or set(tables) != set(_SCHEMA)
    ):
        raise WorkspaceError("The database is not a recognized EraSeMap workspace.")
    row = db.execute("SELECT token FROM workspace_identity WHERE id = 1").fetchone()
    if row is None or not isinstance(row[0], str) or _TOKEN.fullmatch(row[0]) is None:
        raise WorkspaceError("The workspace identity is missing or invalid.")
    token: str = row[0]
    return token


def _subject_reference(subject_id: str) -> None:
    if not isinstance(subject_id, str) or _REFERENCE.fullmatch(subject_id) is None:
        raise WorkspaceError("Use an opaque local subject reference of 1 to 128 characters.")


def _read_plan(db: sqlite3.Connection, workspace_id: str, plan_id: str) -> _Plan:
    if not isinstance(plan_id, str) or _TOKEN.fullmatch(plan_id) is None:
        raise WorkspaceError("The erasure plan identifier is invalid.")
    row = db.execute(
        """SELECT plan_id, subject_id, records, projection, managed_snapshot,
                  state_digest, plan_digest, created_at, expires_at,
                  approved_digest, approved_at, executed_at
           FROM erasure_plans WHERE plan_id = ?""",
        (plan_id,),
    ).fetchone()
    if row is None:
        raise WorkspaceError("The erasure plan was not found.")
    plan = _Plan(*row)
    if (
        not isinstance(plan.subject_id, str)
        or _REFERENCE.fullmatch(plan.subject_id) is None
        or any(not isinstance(value, int) or value < 0 for value in plan.counts().values())
        or not isinstance(plan.state_digest, str)
        or _DIGEST.fullmatch(plan.state_digest) is None
        or not isinstance(plan.created_at, int)
        or not isinstance(plan.expires_at, int)
        or any(
            value is not None and not isinstance(value, int)
            for value in (plan.approved_at, plan.executed_at)
        )
        or plan.plan_digest != plan.digest(workspace_id)
        or (plan.approved_at is not None and plan.approved_digest != plan.plan_digest)
    ):
        raise WorkspaceError("The stored erasure plan failed its integrity check.")
    return plan


def _tombstone(db: sqlite3.Connection, subject_id: str) -> str | None:
    row = db.execute(
        "SELECT plan_id FROM tombstones WHERE subject_id = ?", (subject_id,)
    ).fetchone()
    if row is None:
        return None
    plan_id: str = row[0]
    return plan_id


def _counts(db: sqlite3.Connection, subject_id: str) -> dict[str, int]:
    return {
        store: db.execute(
            f"SELECT count(*) FROM {store} WHERE subject_id = ?", (subject_id,)
        ).fetchone()[0]
        for store in _STORES
    }


def _metadata(subject_id: str, counts: dict[str, int], tombstone: str | None) -> dict[str, object]:
    return {
        "subject_id": subject_id,
        "scope": _SCOPE,
        "counts": counts,
        "tombstone_present": tombstone is not None,
    }


def _subject_state(db: sqlite3.Connection, subject_id: str) -> tuple[dict[str, int], str]:
    digest = hashlib.sha256()
    counts: dict[str, int] = {}
    for store in _STORES:
        counts[store] = 0
        rows = db.execute(
            f"SELECT record_id, payload, revision FROM {store} "
            "WHERE subject_id = ? ORDER BY record_id",
            (subject_id,),
        )
        for row in rows:
            digest.update(canonical_json((store, *row)))
            digest.update(b"\n")
            counts[store] += 1
    return counts, "sha256:" + digest.hexdigest()


def _require_fresh(db: sqlite3.Connection, plan: _Plan, now: int) -> None:
    if not plan.created_at <= now < plan.expires_at or (
        plan.approved_at is not None and now < plan.approved_at
    ):
        raise WorkspaceError("The erasure plan is outside its approval window. Prepare a new plan.")
    if _tombstone(db, plan.subject_id) is not None:
        raise WorkspaceError("The subject already has a deletion tombstone.")
    if _subject_state(db, plan.subject_id) != (plan.counts(), plan.state_digest):
        raise WorkspaceError("The workspace data changed after preparation. Prepare a new plan.")


def _check_integrity(db: sqlite3.Connection) -> None:
    if (
        db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]
        or db.execute("PRAGMA foreign_key_check").fetchone() is not None
    ):
        raise WorkspaceError("The workspace database failed its SQLite integrity check.")


def _executed_ledger(db: sqlite3.Connection, workspace_id: str) -> dict[str, _Plan]:
    ledger: dict[str, _Plan] = {}
    for subject_id, plan_id in db.execute("SELECT subject_id, plan_id FROM tombstones"):
        plan = _read_plan(db, workspace_id, plan_id)
        if plan.subject_id != subject_id or plan.executed_at is None:
            raise WorkspaceError("A deletion tombstone does not match an executed plan.")
        ledger[subject_id] = plan
    executed = db.execute(
        "SELECT count(*) FROM erasure_plans WHERE executed_at IS NOT NULL"
    ).fetchone()[0]
    if executed != len(ledger):
        raise WorkspaceError("An executed plan is missing its deletion tombstone.")
    return ledger


def _has_sidecars(path: Path) -> bool:
    return any(os.path.lexists(f"{path}{suffix}") for suffix in ("-journal", "-wal", "-shm"))


def _file_revision(info: os.stat_result) -> tuple[int, int, int, int, int]:
    # Reading may change atime. Size, mtime and ctime detect in-place changes.
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _copy_backup_bytes(backup: Path, identity: tuple[int, int], staged: Path) -> str:
    if _has_sidecars(backup):
        raise WorkspaceError("The backup must be a standalone SQLite file.")
    before = _regular_file_stat(backup)
    changed = "The backup database file has changed."
    if (before.st_dev, before.st_ino) != identity:
        raise WorkspaceError(changed)

    revision = _file_revision(before)
    digest = hashlib.sha256()
    copied = 0
    # Guard against a replacement symlink or special file between lstat and open.
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        with os.fdopen(os.open(backup, flags), "rb") as source:
            if _file_revision(os.fstat(source.fileno())) != revision:
                raise WorkspaceError(changed)
            target_fd = os.open(staged, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(target_fd, "wb") as target:
                while chunk := source.read(1024 * 1024):
                    copied += len(chunk)
                    if copied > before.st_size:
                        raise WorkspaceError(changed)
                    target.write(chunk)
                    digest.update(chunk)
            if (
                copied != before.st_size
                or _file_revision(os.fstat(source.fileno())) != revision
                or _file_revision(_regular_file_stat(backup)) != revision
                or _has_sidecars(backup)
            ):
                raise WorkspaceError(changed)
    except OSError:
        raise WorkspaceError("The standalone backup could not be read and staged.") from None
    return "sha256:" + digest.hexdigest()


def _require_new_destination(path: Path) -> None:
    if os.path.lexists(path) or _has_sidecars(path):
        raise WorkspaceError("The destination must be a new file without SQLite sidecars.")


@contextmanager
def _staged_database(destination: Path) -> Iterator[Path]:
    _require_new_destination(destination)
    try:
        with TemporaryDirectory(prefix=".erasemap-", dir=destination.parent) as directory:
            staged = Path(directory) / "workspace.sqlite"
            os.close(os.open(staged, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
            yield staged
    except FileExistsError:
        raise WorkspaceError("The destination must be a new file.") from None
    except OSError:
        raise WorkspaceError("Could not create the destination in its parent directory.") from None


def _copy_database(source: sqlite3.Connection, destination: Path) -> None:
    with closing(sqlite3.connect(f"{destination.as_uri()}?mode=rw", uri=True, timeout=5)) as db:
        source.backup(db)
        # WAL changes must travel with the database into a standalone output file.
        if db.execute("PRAGMA journal_mode = DELETE").fetchone() != ("delete",):
            raise WorkspaceError("Could not make the SQLite copy standalone.")


def _rebuild_staged_database(staged: Path) -> None:
    # Rebuild into a fresh file in the same private staging directory.
    rebuilt = staged.with_name("rebuilt.sqlite")
    try:
        os.close(os.open(rebuilt, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        with closing(sqlite3.connect(f"{staged.as_uri()}?mode=rw", uri=True, timeout=5)) as db:
            db.execute("PRAGMA trusted_schema = OFF")
            db.execute("PRAGMA synchronous = FULL")
            db.execute("VACUUM INTO ?", (str(rebuilt),))
        if _has_sidecars(rebuilt):
            raise WorkspaceError("The rebuilt SQLite copy still has sidecar files.")
        with _transaction(rebuilt, write=False, immutable=True) as db:
            if db.execute("PRAGMA freelist_count").fetchone() != (0,):
                raise WorkspaceError("The rebuilt SQLite copy still has unused pages.")
            _check_integrity(db)
        os.replace(rebuilt, staged)
    except (sqlite3.Error, OSError):
        raise WorkspaceError("Could not rebuild the staged SQLite copy.") from None


def _publish_database(staged: Path, destination: Path) -> None:
    _require_new_destination(destination)
    if _has_sidecars(staged):
        raise WorkspaceError("The staged SQLite copy still has sidecar files.")
    os.link(staged, destination)


def _check_backup_lineage(db: sqlite3.Connection, workspace_id: str) -> None:
    if _workspace_id(db, allow_backup=True) != workspace_id:
        raise WorkspaceError("The backup belongs to a different workspace lineage.")


def _check_backup_ledger(
    db: sqlite3.Connection, workspace_id: str, ledger: dict[str, _Plan]
) -> None:
    old_ledger = _executed_ledger(db, workspace_id)
    if any(ledger.get(subject_id) != plan for subject_id, plan in old_ledger.items()):
        raise WorkspaceError("The trusted deletion ledger does not match the backup.")


def _validate_and_hash_backup(
    backup: Path,
    live_identity: tuple[int, int],
    workspace_id: str,
    ledger: dict[str, _Plan],
) -> str:
    identity = _file_identity(backup)
    if identity == live_identity:
        raise WorkspaceError("The backup must be separate from the live workspace.")
    try:
        with TemporaryDirectory(prefix=".erasemap-") as directory:
            staged = Path(directory) / "backup.sqlite"
            digest = _copy_backup_bytes(backup, identity, staged)
            with _transaction(staged, write=False, immutable=True) as db:
                _check_backup_lineage(db, workspace_id)
                _check_integrity(db)
                _check_backup_ledger(db, workspace_id, ledger)
            return digest
    except OSError:
        raise WorkspaceError("Could not create a private backup staging file.") from None


def _restore_staged_database(
    backup: Path,
    backup_identity: tuple[int, int],
    staged: Path,
    workspace_id: str,
    ledger: dict[str, _Plan],
) -> dict[str, object]:
    if _has_sidecars(backup):
        raise WorkspaceError("The backup must be a standalone SQLite file.")
    with _transaction(backup, write=False, immutable=True) as source:
        if _file_identity(backup) != backup_identity:
            raise WorkspaceError("The backup database file has changed.")
        _check_backup_lineage(source, workspace_id)
        _copy_database(source, staged)
    if _file_identity(backup) != backup_identity or _has_sidecars(backup):
        raise WorkspaceError("The backup database file has changed.")
    with _transaction(staged, write=True) as db:
        _check_integrity(db)
        _check_backup_ledger(db, workspace_id, ledger)

        db.execute("DELETE FROM tombstones")
        db.executemany(
            "INSERT OR REPLACE INTO erasure_plans VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (astuple(plan) for plan in ledger.values()),
        )
        discarded = db.execute("DELETE FROM erasure_plans WHERE executed_at IS NULL").rowcount
        db.executemany(
            "INSERT INTO tombstones VALUES (?, ?)",
            ((plan.subject_id, plan.plan_id) for plan in ledger.values()),
        )
        erased_counts = {
            table: db.execute(
                f"DELETE FROM {table} WHERE subject_id IN (SELECT subject_id FROM tombstones)"
            ).rowcount
            for table in _STORES
        }
        db.execute(f"PRAGMA application_id = {_APPLICATION_ID}")
    _rebuild_staged_database(staged)
    with _transaction(staged, write=False, immutable=True) as db:
        if _workspace_id(db) != workspace_id or _executed_ledger(db, workspace_id) != ledger:
            raise WorkspaceError("The restored deletion ledger does not match the journal.")
        for table in _STORES:
            if (
                db.execute(
                    f"SELECT 1 FROM {table} WHERE subject_id IN "
                    "(SELECT subject_id FROM tombstones) LIMIT 1"
                ).fetchone()
                is not None
            ):
                raise WorkspaceError("The restored SQLite copy contains an erased subject.")
    return {
        "restored": True,
        "tombstones_applied": len(ledger),
        "erased_counts": erased_counts,
        "discarded_plans": discarded,
    }


class LocalErasureWorkspace:
    """Application-owned SQLite records, projection, and replayable snapshot."""

    def __init__(self, db_path: Path) -> None:
        self._path = db_path.absolute()
        self._file = _file_identity(self._path)
        with _transaction(self._path, write=False) as db:
            self._check_file()
            self._id = _workspace_id(db)

    @classmethod
    def initialize(cls, db_path: Path) -> LocalErasureWorkspace:
        path = db_path.absolute()
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except OSError:
            raise WorkspaceError(
                "Initialization requires a new file in an existing directory."
            ) from None
        try:
            info = os.fstat(fd)
            identity = (info.st_dev, info.st_ino)
        finally:
            os.close(fd)
        try:
            with _transaction(path, write=True) as db:
                if _file_identity(path) != identity:
                    raise WorkspaceError("The workspace database file has changed.")
                for statement in _SCHEMA:
                    db.execute(statement)
                db.execute(f"PRAGMA application_id = {_APPLICATION_ID}")
                db.execute(f"PRAGMA user_version = {_VERSION}")
                db.execute("INSERT INTO workspace_identity VALUES (1, ?)", (secrets.token_hex(16),))
            return cls(path)
        except WorkspaceError:
            if path.exists() and _file_identity(path) == identity:
                path.unlink(missing_ok=True)
            raise

    def _check_file(self) -> None:
        if _file_identity(self._path) != self._file:
            raise WorkspaceError("The workspace database file has changed.")

    @contextmanager
    def _database(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        self._check_file()
        with _transaction(self._path, write=write) as db:
            self._check_file()
            if _workspace_id(db) != self._id:
                raise WorkspaceError("The workspace identity has changed.")
            yield db

    def backup(self, destination: Path) -> dict[str, object]:
        """Write a rebuilt standalone snapshot marked as a backup."""
        path = destination.absolute()
        with self._database() as source, _staged_database(path) as staged:
            _copy_database(source, staged)
            with _transaction(staged, write=True) as db:
                _check_integrity(db)
                db.execute(f"PRAGMA application_id = {_BACKUP_APPLICATION_ID}")
            _rebuild_staged_database(staged)
            with _transaction(staged, write=False, immutable=True) as db:
                if (
                    db.execute("PRAGMA application_id").fetchone() != (_BACKUP_APPLICATION_ID,)
                    or _workspace_id(db, allow_backup=True) != self._id
                ):
                    raise WorkspaceError("The rebuilt SQLite backup has an invalid identity.")
                _executed_ledger(db, self._id)
            self._check_file()
            _publish_database(staged, path)
        return {"backed_up": True}

    def restore(self, backup_path: Path, destination: Path) -> dict[str, object]:
        """Build a new workspace using this live workspace's current deletion ledger."""
        backup = backup_path.absolute()
        path = destination.absolute()
        backup_identity = _file_identity(backup)
        if backup_identity == self._file:
            raise WorkspaceError("The backup must be separate from the live workspace.")

        # Keep the live SQLite write lock until the checked copy is visible.
        with self._database(write=True) as authority, _staged_database(path) as staged:
            _check_integrity(authority)
            ledger = _executed_ledger(authority, self._id)
            result = _restore_staged_database(backup, backup_identity, staged, self._id, ledger)
            self._check_file()
            _publish_database(staged, path)
        return result

    def export_recovery_journal(
        self, key: Ed25519PrivateKey, *, backup_path: Path | None = None
    ) -> bytes:
        """Sign the executed ledger and optionally bind it to a standalone backup."""
        with self._database() as db:
            _check_integrity(db)
            ledger = _executed_ledger(db, self._id)
            backup_sha256 = None
            if backup_path is not None:
                backup_sha256 = _validate_and_hash_backup(
                    backup_path.absolute(), self._file, self._id, ledger
                )
            journal = RecoveryJournal(
                workspace_id=self._id,
                plans=tuple(asdict(plan) for plan in ledger.values()),
                issued_at=int(time.time()),
                backup_sha256=backup_sha256,
            )
        self._check_file()
        try:
            return seal_recovery_journal(journal, key)
        except RecoveryJournalError as error:
            raise WorkspaceError(str(error)) from None

    @staticmethod
    def restore_from_journal(
        backup_path: Path,
        destination: Path,
        *,
        raw_journal: bytes,
        public_key: Ed25519PublicKey,
        expected_sha256: str,
        require_backup_binding: bool = False,
    ) -> dict[str, object]:
        """Restore from a standalone backup and an externally pinned executed ledger."""
        try:
            journal = check_recovery_journal(raw_journal, public_key, expected_sha256)
        except RecoveryJournalError as error:
            raise WorkspaceError(str(error)) from None
        if require_backup_binding and journal.backup_sha256 is None:
            raise WorkspaceError("A recovery journal with a signed backup binding is required.")
        ledger: dict[str, _Plan] = {}
        for fields in journal.plans:
            # The codec validates the field names, types, and execution and approval state.
            plan = _Plan(**cast(dict[str, Any], fields))
            if plan.plan_digest != plan.digest(journal.workspace_id):
                raise WorkspaceError("The recovery journal contains an inconsistent erasure plan.")
            ledger[plan.subject_id] = plan

        backup = backup_path.absolute()
        path = destination.absolute()
        backup_identity = _file_identity(backup)
        with _staged_database(path) as staged:
            if journal.backup_sha256 is not None:
                authenticated = staged.with_name("backup.sqlite")
                verified_sha256 = _copy_backup_bytes(backup, backup_identity, authenticated)
                if verified_sha256 != journal.backup_sha256:
                    raise WorkspaceError(
                        "The backup SHA-256 checksum differs from the signed recovery journal."
                    )
                backup = authenticated
                backup_identity = _file_identity(backup)
            result = _restore_staged_database(
                backup, backup_identity, staged, journal.workspace_id, ledger
            )
            _publish_database(staged, path)
        if journal.backup_sha256 is not None:
            result["verified_backup_sha256"] = journal.backup_sha256
        return result

    def put(self, subject_id: str, record_id: str, payload: str) -> None:
        _subject_reference(subject_id)
        if not isinstance(record_id, str) or _REFERENCE.fullmatch(record_id) is None:
            raise WorkspaceError("Use an opaque local record reference of 1 to 128 characters.")
        if not isinstance(payload, str):
            raise WorkspaceError("The workspace record payload must be text.")
        with self._database(write=True) as db:
            if _tombstone(db, subject_id) is not None:
                raise WorkspaceError("The subject has a deletion tombstone.")
            values = (subject_id, record_id, payload, secrets.token_hex(16))
            for store in ("records", "projection"):
                db.execute(
                    f"""INSERT INTO {store} VALUES (?, ?, ?, ?)
                        ON CONFLICT (subject_id, record_id) DO UPDATE SET
                        payload = excluded.payload, revision = excluded.revision""",
                    values,
                )

    def snapshot(self) -> int:
        """Replace the managed snapshot with currently recoverable live records."""
        with self._database(write=True) as db:
            db.execute("DELETE FROM managed_snapshot")
            return db.execute(
                f"INSERT INTO managed_snapshot SELECT s.* FROM records AS s WHERE {_RECOVERABLE}"
            ).rowcount

    def replay(self) -> int:
        """Replay eligible snapshot entries without replacing newer live records."""
        with self._database(write=True) as db:
            eligible: int = db.execute(
                f"SELECT count(*) FROM managed_snapshot AS s WHERE {_RECOVERABLE}"
            ).fetchone()[0]
            db.execute(
                f"""INSERT INTO records SELECT s.* FROM managed_snapshot AS s WHERE {_RECOVERABLE}
                    ON CONFLICT (subject_id, record_id) DO NOTHING"""
            )
            db.execute(
                f"""INSERT INTO projection
                    SELECT r.* FROM records AS r JOIN managed_snapshot AS s
                    USING (subject_id, record_id) WHERE {_RECOVERABLE}
                    ON CONFLICT (subject_id, record_id) DO UPDATE SET
                    payload = excluded.payload, revision = excluded.revision"""
            )
            return eligible

    def inspect(self, subject_id: str) -> dict[str, object]:
        _subject_reference(subject_id)
        with self._database() as db:
            return _metadata(subject_id, _counts(db, subject_id), _tombstone(db, subject_id))

    def prepare(self, subject_id: str) -> dict[str, object]:
        """Prepare a plan for a subject with at least one registered copy."""
        _subject_reference(subject_id)
        with self._database(write=True) as db:
            if _tombstone(db, subject_id) is not None:
                raise WorkspaceError("The subject already has a deletion tombstone.")
            counts, state_digest = _subject_state(db, subject_id)
            if not any(counts.values()):
                raise WorkspaceError("No registered records were found for this subject.")
            now = int(time.time())
            expires_at = now + _PLAN_LIFETIME_SECONDS
            plan_id = secrets.token_hex(16)
            plan_digest = _plan_digest(
                self._id,
                plan_id,
                subject_id,
                counts,
                state_digest,
                now,
                expires_at,
            )
            db.execute(
                """INSERT INTO erasure_plans
                   (plan_id, subject_id, records, projection, managed_snapshot,
                    state_digest, plan_digest, created_at, expires_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (plan_id, subject_id, *counts.values(), state_digest, plan_digest, now, expires_at),
            )
            plan = _read_plan(db, self._id, plan_id)
            return {**plan.response(now), "tombstone_present": False}

    def plan(self, plan_id: str) -> dict[str, object]:
        with self._database() as db:
            plan = _read_plan(db, self._id, plan_id)
            return {
                **plan.response(int(time.time())),
                "tombstone_present": _tombstone(db, plan.subject_id) is not None,
            }

    def approve(self, plan_id: str, plan_digest: str) -> dict[str, object]:
        """Record the owner's approval of this exact plan from the local CLI."""
        with self._database(write=True) as db:
            plan = _read_plan(db, self._id, plan_id)
            if plan.plan_digest != plan_digest:
                raise WorkspaceError("The approval digest does not match the erasure plan.")
            if plan.executed_at is not None:
                raise WorkspaceError("The erasure plan has already been executed.")
            now = int(time.time())
            _require_fresh(db, plan, now)
            if plan.approved_at is None:
                db.execute(
                    "UPDATE erasure_plans SET approved_at = ?, approved_digest = ? "
                    "WHERE plan_id = ?",
                    (now, plan_digest, plan_id),
                )
                plan = _read_plan(db, self._id, plan_id)
            return {**plan.response(now), "tombstone_present": False}

    def execute(self, plan_id: str, *, confirmed_digest: str | None = None) -> dict[str, object]:
        """Execute a saved approval or confirm the displayed plan in the same transaction."""
        with self._database(write=True) as db:
            plan = _read_plan(db, self._id, plan_id)
            if confirmed_digest is not None and confirmed_digest != plan.plan_digest:
                raise WorkspaceError("The approval digest does not match the erasure plan.")
            now = int(time.time())
            if plan.executed_at is None:
                if plan.approved_at is None and confirmed_digest is None:
                    raise WorkspaceError("The erasure plan requires approval in the local CLI.")
                _require_fresh(db, plan, now)
                if plan.approved_at is None:
                    db.execute(
                        "UPDATE erasure_plans SET approved_at = ?, approved_digest = ? "
                        "WHERE plan_id = ?",
                        (now, confirmed_digest, plan_id),
                    )
                for store in _STORES:
                    db.execute(f"DELETE FROM {store} WHERE subject_id = ?", (plan.subject_id,))
                db.execute("INSERT INTO tombstones VALUES (?, ?)", (plan.subject_id, plan_id))
                db.execute(
                    "UPDATE erasure_plans SET executed_at = ? WHERE plan_id = ?",
                    (now, plan_id),
                )
                plan = _read_plan(db, self._id, plan_id)
            return {
                **plan.response(now),
                **_metadata(
                    plan.subject_id, _counts(db, plan.subject_id), _tombstone(db, plan.subject_id)
                ),
                "erased_counts": plan.counts(),
            }

    def verify(self, plan_id: str) -> dict[str, object]:
        with self._database() as db:
            plan = _read_plan(db, self._id, plan_id)
            tombstone = _tombstone(db, plan.subject_id)
            counts = _counts(db, plan.subject_id)
            replay_eligible: int = db.execute(
                f"""SELECT count(*) FROM managed_snapshot AS s
                    WHERE s.subject_id = ? AND {_RECOVERABLE}""",
                (plan.subject_id,),
            ).fetchone()[0]
            now = int(time.time())
            tombstone_matches = tombstone == plan_id
            observed = PhysicalOutcome(
                primary_absent=counts["records"] == 0,
                derivative_present=counts["projection"] > 0,
                recovery_recurrence=replay_eligible > 0,
                coverage_complete=plan.executed_at is not None,
                # This outcome covers only the target. No rows are retained for this subject.
                retained_before=0,
                retained_after=0,
            )
            verdict = decide_physical_outcome(observed, ()).erasemap_verdict
            if verdict == "COMPLETE":
                verdict = (
                    "COMPLETE_WITHIN_ENVELOPE"
                    if tombstone_matches and counts["managed_snapshot"] == 0
                    else "INCOMPLETE"
                )
            evidence = {
                **plan.response(now),
                **_metadata(plan.subject_id, counts, tombstone),
                "before_counts": plan.counts(),
                "verified_at": now,
                "tombstone_matches_plan": tombstone_matches,
                "replay_eligible": replay_eligible,
                "verdict": verdict,
            }
            return {
                **evidence,
                "proof_digest": commitment({"domain": "erasemap-workspace-proof-v1", **evidence}),
            }
