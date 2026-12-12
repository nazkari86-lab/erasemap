from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from hmac import compare_digest
from typing import TypeGuard, cast

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from erasemap.proof_bundle import canonical_json

MAX_JOURNAL_BYTES = 16 * 1024 * 1024

_DOMAIN = "erasemap-workspace-recovery-journal"
_LEGACY_VERSION = 1
_BACKUP_BOUND_VERSION = 2
_TOKEN = re.compile(r"[0-9a-f]{32}")
_REFERENCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
_SIGNATURE = re.compile(r"[0-9a-f]{128}")
_COUNTS = ("records", "projection", "managed_snapshot")
_PLAN_FIELDS = {
    "plan_id",
    "subject_id",
    *_COUNTS,
    "state_digest",
    "plan_digest",
    "created_at",
    "expires_at",
    "approved_digest",
    "approved_at",
    "executed_at",
}
_JOURNAL_FIELDS = {"domain", "version", "workspace_id", "plans", "issued_at", "signature"}
_BACKUP_BOUND_FIELDS = {*_JOURNAL_FIELDS, "backup_sha256"}


class RecoveryJournalError(ValueError):
    """A recovery journal could not be serialized or authenticated."""


@dataclass(frozen=True)
class RecoveryJournal:
    """Completed deletion metadata for a workspace and, optionally, an exact backup."""

    workspace_id: str
    plans: tuple[dict[str, object], ...]
    issued_at: int
    backup_sha256: str | None = None


def journal_sha256(raw: bytes) -> str:
    """Return the checksum of the exact journal file bytes."""
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def _matches(value: object, pattern: re.Pattern[str]) -> TypeGuard[str]:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _sqlite_integer(value: object) -> TypeGuard[int]:
    return type(value) is int and -(2**63) <= value < 2**63


def _completed_plans(plans: Iterable[object]) -> tuple[dict[str, object], ...]:
    by_subject: dict[str, dict[str, object]] = {}
    plan_ids: set[str] = set()
    for entry in plans:
        if not isinstance(entry, dict) or entry.keys() != _PLAN_FIELDS:
            raise RecoveryJournalError("Recovery journal plan has unexpected fields.")
        plan = cast(dict[str, object], entry).copy()
        plan_id, subject_id = plan["plan_id"], plan["subject_id"]
        if not _matches(plan_id, _TOKEN) or not _matches(subject_id, _REFERENCE):
            raise RecoveryJournalError("Recovery journal plan has an invalid identifier.")
        if subject_id in by_subject or plan_id in plan_ids:
            raise RecoveryJournalError("Recovery journal has a duplicate subject or plan.")
        for field in _COUNTS:
            count = plan[field]
            if not _sqlite_integer(count) or count < 0:
                raise RecoveryJournalError("Recovery journal plan has an invalid record count.")
        if not all(_matches(plan[field], _DIGEST) for field in ("state_digest", "plan_digest")):
            raise RecoveryJournalError("Recovery journal plan has an invalid digest.")
        created = plan["created_at"]
        expires = plan["expires_at"]
        approved = plan["approved_at"]
        executed = plan["executed_at"]
        if (
            plan["approved_digest"] != plan["plan_digest"]
            or not _sqlite_integer(created)
            or not _sqlite_integer(expires)
            or not _sqlite_integer(approved)
            or not _sqlite_integer(executed)
            or not created <= approved <= executed < expires
        ):
            raise RecoveryJournalError("Invalid completed plan disposition in recovery journal.")
        by_subject[subject_id] = plan
        plan_ids.add(plan_id)
    return tuple(by_subject[subject_id] for subject_id in sorted(by_subject))


def _backup_digest(value: object) -> str:
    if not _matches(value, _DIGEST):
        raise RecoveryJournalError("Recovery journal has an invalid backup SHA-256 digest.")
    return value


def _journal(
    workspace_id: object,
    plans: Iterable[object],
    issued_at: object,
    backup_sha256: str | None,
) -> RecoveryJournal:
    if not _matches(workspace_id, _TOKEN):
        raise RecoveryJournalError("Recovery journal has an invalid workspace identity.")
    if not _sqlite_integer(issued_at) or issued_at < 0:
        raise RecoveryJournalError("Recovery journal has an invalid issuance timestamp.")
    return RecoveryJournal(workspace_id, _completed_plans(plans), issued_at, backup_sha256)


def _signing_payload(journal: RecoveryJournal) -> dict[str, object]:
    payload: dict[str, object] = {
        "domain": _DOMAIN,
        "version": _LEGACY_VERSION,
        "workspace_id": journal.workspace_id,
        "plans": journal.plans,
        "issued_at": journal.issued_at,
    }
    if journal.backup_sha256 is not None:
        payload.update(version=_BACKUP_BOUND_VERSION, backup_sha256=journal.backup_sha256)
    return payload


def _unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise RecoveryJournalError("Recovery journal has duplicate JSON fields.")
    return fields


def _parse_integer(value: str) -> int:
    # Enough digits for any SQLite integer, including the minus sign.
    if len(value) > 20:
        raise RecoveryJournalError("Recovery journal has an out-of-range integer.")
    return int(value)


def seal_recovery_journal(journal: RecoveryJournal, key: Ed25519PrivateKey) -> bytes:
    """Sign and encode the completed plans in a canonical order."""
    if not isinstance(journal.plans, tuple):
        raise RecoveryJournalError("Recovery journal plans must be a tuple.")
    backup_sha256 = journal.backup_sha256
    if backup_sha256 is not None:
        backup_sha256 = _backup_digest(backup_sha256)
    checked = _journal(journal.workspace_id, journal.plans, journal.issued_at, backup_sha256)
    payload = _signing_payload(checked)
    signature = key.sign(canonical_json(payload))
    raw = canonical_json({**payload, "signature": signature.hex()})
    if len(raw) > MAX_JOURNAL_BYTES:
        raise RecoveryJournalError("Recovery journal exceeds the size limit.")
    return raw


def check_recovery_journal(
    raw: bytes, key: Ed25519PublicKey, expected_sha256: str
) -> RecoveryJournal:
    """Authenticate the journal against an independently pinned key and exact checkpoint."""
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_JOURNAL_BYTES:
        raise RecoveryJournalError("Recovery journal must be nonempty bytes within the size limit.")
    if not _matches(expected_sha256, _DIGEST):
        raise RecoveryJournalError("Expected recovery journal checksum must be a SHA-256 digest.")
    if not compare_digest(journal_sha256(raw), expected_sha256):
        raise RecoveryJournalError("Recovery journal checksum differs from the pinned checkpoint.")
    try:
        envelope: object = json.loads(
            raw.decode("utf-8"), object_pairs_hook=_unique_fields, parse_int=_parse_integer
        )
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        raise RecoveryJournalError("Recovery journal is not valid UTF-8 JSON.") from None
    if not isinstance(envelope, dict) or not _JOURNAL_FIELDS <= envelope.keys():
        raise RecoveryJournalError("Recovery journal has unexpected fields.")
    version = envelope["version"]
    if (
        envelope["domain"] != _DOMAIN
        or type(version) is not int
        or version not in (_LEGACY_VERSION, _BACKUP_BOUND_VERSION)
    ):
        raise RecoveryJournalError("Recovery journal has an unsupported domain or version.")
    fields = _JOURNAL_FIELDS if version == _LEGACY_VERSION else _BACKUP_BOUND_FIELDS
    if envelope.keys() != fields:
        raise RecoveryJournalError("Recovery journal has unexpected fields.")
    backup_sha256 = None
    if version == _BACKUP_BOUND_VERSION:
        backup_sha256 = _backup_digest(envelope["backup_sha256"])
    signature, plans = envelope["signature"], envelope["plans"]
    if not _matches(signature, _SIGNATURE) or not isinstance(plans, list):
        raise RecoveryJournalError("Recovery journal has an invalid signature or plan list.")
    journal = _journal(envelope["workspace_id"], plans, envelope["issued_at"], backup_sha256)
    payload = _signing_payload(journal)
    if canonical_json({**payload, "signature": signature}) != raw:
        raise RecoveryJournalError("Recovery journal is not in canonical form.")
    try:
        key.verify(bytes.fromhex(signature), canonical_json(payload))
    except InvalidSignature:
        raise RecoveryJournalError("Recovery journal signature verification failed.") from None
    return journal
