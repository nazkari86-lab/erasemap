from __future__ import annotations

import json
from dataclasses import replace

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from erasemap import recovery_journal
from erasemap.proof_bundle import canonical_json
from erasemap.recovery_journal import (
    RecoveryJournal,
    RecoveryJournalError,
    check_recovery_journal,
    journal_sha256,
    seal_recovery_journal,
)

_KEY = Ed25519PrivateKey.from_private_bytes(bytes(range(32)))
_WORKSPACE_ID = "ab" * 16
_PLAN_ID = "cd" * 16
_PLAN_DIGEST = "sha256:d47df95d23ffe83021e440f387a2a763d1f2ca30f04d708dc642e20fe31db054"
_FIXTURE_SHA256 = "sha256:d206a17ad674126bc6fe9b6b1a72be162209df3e6254002d4d9e497cea4af84a"
_BOUND_FIXTURE_SHA256 = "sha256:b90c2287b9904964124ab06579195fff6aafff4edff08d06c989921c69b1672e"
_BACKUP_SHA256 = journal_sha256(b"backup bytes")


@pytest.fixture
def journal() -> RecoveryJournal:
    plan: dict[str, object] = {
        "plan_id": _PLAN_ID,
        "subject_id": "subject.1",
        "records": 2,
        "projection": 2,
        "managed_snapshot": 1,
        "state_digest": "sha256:" + "12" * 32,
        "plan_digest": _PLAN_DIGEST,
        "created_at": 100,
        "expires_at": 1000,
        "approved_digest": _PLAN_DIGEST,
        "approved_at": 200,
        "executed_at": 250,
    }
    return RecoveryJournal(_WORKSPACE_ID, (plan,), 300)


@pytest.fixture
def raw(journal: RecoveryJournal) -> bytes:
    return seal_recovery_journal(journal, _KEY)


def _check(raw: bytes) -> RecoveryJournal:
    return check_recovery_journal(raw, _KEY.public_key(), journal_sha256(raw))


def _resign(envelope: dict[str, object]) -> bytes:
    body = {key: value for key, value in envelope.items() if key != "signature"}
    return canonical_json({**body, "signature": _KEY.sign(canonical_json(body)).hex()})


def test_fixed_ed25519_checkpoint_round_trips(journal: RecoveryJournal, raw: bytes) -> None:
    assert journal_sha256(raw) == _FIXTURE_SHA256
    assert check_recovery_journal(raw, _KEY.public_key(), _FIXTURE_SHA256) == journal


def test_backup_bound_checkpoint_round_trips(journal: RecoveryJournal) -> None:
    bound = replace(journal, backup_sha256=_BACKUP_SHA256)
    raw = seal_recovery_journal(bound, _KEY)
    assert journal_sha256(raw) == _BOUND_FIXTURE_SHA256
    envelope = json.loads(raw)
    assert envelope["version"] == 2
    assert envelope["backup_sha256"] == _BACKUP_SHA256
    assert raw == _resign(envelope)
    assert check_recovery_journal(raw, _KEY.public_key(), _BOUND_FIXTURE_SHA256) == bound


def test_changed_backup_digest_fails_signature_with_recomputed_checksum(
    journal: RecoveryJournal,
) -> None:
    bound = replace(journal, backup_sha256=_BACKUP_SHA256)
    envelope = json.loads(seal_recovery_journal(bound, _KEY))
    envelope["backup_sha256"] = journal_sha256(b"different backup bytes")
    with pytest.raises(RecoveryJournalError, match="signature verification failed"):
        _check(canonical_json(envelope))


def test_removing_backup_binding_fails_signature_with_recomputed_checksum(
    journal: RecoveryJournal,
) -> None:
    bound = replace(journal, backup_sha256=_BACKUP_SHA256)
    envelope = json.loads(seal_recovery_journal(bound, _KEY))
    del envelope["backup_sha256"]
    envelope["version"] = 1
    with pytest.raises(RecoveryJournalError, match="signature verification failed"):
        _check(canonical_json(envelope))


@pytest.mark.parametrize("value", ["", "01" * 32, "sha256:" + "AB" * 32, "sha256:1234"])
def test_rejects_malformed_backup_digest_on_both_input_paths(
    journal: RecoveryJournal, raw: bytes, value: str
) -> None:
    with pytest.raises(RecoveryJournalError, match="invalid backup SHA-256 digest"):
        seal_recovery_journal(replace(journal, backup_sha256=value), _KEY)

    envelope = json.loads(raw)
    envelope.update(version=2, backup_sha256=value)
    with pytest.raises(RecoveryJournalError, match="invalid backup SHA-256 digest"):
        _check(_resign(envelope))


@pytest.mark.parametrize("value", [None, False, 0, []])
def test_rejects_nontext_backup_digest_in_version_two(raw: bytes, value: object) -> None:
    envelope = json.loads(raw)
    envelope.update(version=2, backup_sha256=value)
    with pytest.raises(RecoveryJournalError, match="invalid backup SHA-256 digest"):
        _check(_resign(envelope))


def test_rejects_extra_fields_in_version_two(raw: bytes) -> None:
    envelope = json.loads(raw)
    envelope.update(version=2, backup_sha256=_BACKUP_SHA256, extra="unsupported")
    with pytest.raises(RecoveryJournalError, match="unexpected fields"):
        _check(_resign(envelope))


def test_serialization_sorts_subjects(journal: RecoveryJournal) -> None:
    first = {**journal.plans[0], "subject_id": "0-subject", "plan_id": "ef" * 16}
    second = journal.plans[0]
    sorted_journal = replace(journal, plans=(first, second))
    raw = seal_recovery_journal(sorted_journal, _KEY)
    assert raw == seal_recovery_journal(replace(journal, plans=(second, first)), _KEY)
    assert _check(raw) == sorted_journal

    envelope = json.loads(raw)
    envelope["plans"].reverse()
    with pytest.raises(RecoveryJournalError, match="canonical form"):
        _check(_resign(envelope))


def test_a_valid_old_journal_cannot_replace_the_pinned_checkpoint(
    journal: RecoveryJournal, raw: bytes
) -> None:
    older = replace(journal, plans=(), issued_at=150)
    older_raw = seal_recovery_journal(older, _KEY)
    assert _check(older_raw) == older
    with pytest.raises(RecoveryJournalError, match="checksum"):
        check_recovery_journal(older_raw, _KEY.public_key(), journal_sha256(raw))


def test_pinned_key_must_match(raw: bytes) -> None:
    other_key = Ed25519PrivateKey.from_private_bytes(bytes(32)).public_key()
    with pytest.raises(RecoveryJournalError, match="signature verification failed"):
        check_recovery_journal(raw, other_key, journal_sha256(raw))


@pytest.mark.parametrize("field", ["issued_at", "workspace_id", "subject_id"])
def test_changed_content_fails_signature_with_recomputed_checksum(raw: bytes, field: str) -> None:
    envelope = json.loads(raw)
    if field == "issued_at":
        envelope[field] = 301
    elif field == "workspace_id":
        envelope[field] = "01" * 16
    else:
        envelope["plans"][0][field] = "subject.2"
    with pytest.raises(RecoveryJournalError, match="signature verification failed"):
        _check(canonical_json(envelope))


def test_only_canonical_bytes_match_a_checkpoint(raw: bytes) -> None:
    formatted = raw + b"\n"
    with pytest.raises(RecoveryJournalError, match="checksum"):
        check_recovery_journal(formatted, _KEY.public_key(), journal_sha256(raw))
    with pytest.raises(RecoveryJournalError, match="canonical form"):
        _check(formatted)


@pytest.mark.parametrize(
    ("field", "value", "error"),
    [
        ("domain", "erasemap-workspace-plan-v1", "domain or version"),
        ("version", True, "domain or version"),
        ("version", 2, "unexpected fields"),
        ("version", 2.0, "domain or version"),
        ("version", 3, "domain or version"),
        ("workspace_id", "0" * 31, "workspace identity"),
        ("issued_at", "300", "issuance timestamp"),
        ("issued_at", 2**63, "issuance timestamp"),
        ("plans", {}, "plan list"),
        ("payload", "private record", "unexpected fields"),
        ("backup_sha256", _BACKUP_SHA256, "unexpected fields"),
    ],
)
def test_rejects_signed_malformed_envelope(
    raw: bytes, field: str, value: object, error: str
) -> None:
    envelope = json.loads(raw)
    envelope[field] = value
    with pytest.raises(RecoveryJournalError, match=error):
        _check(_resign(envelope))


@pytest.mark.parametrize(
    ("field", "value", "error"),
    [
        ("plan_id", "g" * 32, "identifier"),
        ("subject_id", "x" * 129, "identifier"),
        ("records", True, "record count"),
        ("projection", -1, "record count"),
        ("managed_snapshot", 2**63, "record count"),
        ("state_digest", "12" * 32, "invalid digest"),
        ("approved_digest", "sha256:" + "00" * 32, "completed plan disposition"),
        ("approved_at", 99, "completed plan disposition"),
        ("executed_at", None, "completed plan disposition"),
        ("executed_at", 1000, "completed plan disposition"),
        ("payload", "private record", "unexpected fields"),
    ],
)
def test_rejects_malformed_plan_on_both_input_paths(
    journal: RecoveryJournal, raw: bytes, field: str, value: object, error: str
) -> None:
    bad_plan = {**journal.plans[0], field: value}
    with pytest.raises(RecoveryJournalError, match=error):
        seal_recovery_journal(replace(journal, plans=(bad_plan,)), _KEY)

    envelope = json.loads(raw)
    envelope["plans"][0] = bad_plan
    with pytest.raises(RecoveryJournalError, match=error):
        _check(_resign(envelope))


@pytest.mark.parametrize(
    "variation", [{"plan_id": "ef" * 16}, {"subject_id": "subject.2"}]
)
def test_rejects_duplicate_subject_or_plan_id(
    journal: RecoveryJournal, variation: dict[str, object]
) -> None:
    plan = journal.plans[0]
    repeated = replace(journal, plans=(plan, {**plan, **variation}))
    with pytest.raises(RecoveryJournalError, match="duplicate subject or plan"):
        seal_recovery_journal(repeated, _KEY)


@pytest.mark.parametrize(
    ("old", "new", "error"),
    [
        (b'"version":1', b'"version":1,"version":1', "duplicate JSON fields"),
        (b'"records":2', b'"records":2,"records":2', "duplicate JSON fields"),
        (b'"signature":"', b'"signature":"00', "invalid signature"),
        (b'"records":2', b'"records":1' + b"0" * 5000, "out-of-range integer"),
        (b'"subject.1"', b'"\xff"', "valid UTF-8 JSON"),
    ],
)
def test_rejects_invalid_wire_encoding(raw: bytes, old: bytes, new: bytes, error: str) -> None:
    assert old in raw
    with pytest.raises(RecoveryJournalError, match=error):
        _check(raw.replace(old, new, 1))


def test_requires_a_well_formed_checkpoint_pin(raw: bytes) -> None:
    with pytest.raises(RecoveryJournalError, match="must be a SHA-256 digest"):
        check_recovery_journal(raw, _KEY.public_key(), journal_sha256(raw)[len("sha256:") :])


def test_applies_the_file_size_limit_on_both_paths(
    journal: RecoveryJournal, raw: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(recovery_journal, "MAX_JOURNAL_BYTES", len(raw))
    assert seal_recovery_journal(journal, _KEY) == raw
    assert _check(raw) == journal
    monkeypatch.setattr(recovery_journal, "MAX_JOURNAL_BYTES", len(raw) - 1)
    with pytest.raises(RecoveryJournalError, match="size limit"):
        seal_recovery_journal(journal, _KEY)
    with pytest.raises(RecoveryJournalError, match="size limit"):
        _check(raw)
