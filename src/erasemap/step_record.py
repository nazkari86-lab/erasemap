"""Separate trainer and verifier. Count completed optimizer calls after a restore."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from secrets import token_hex
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from erasemap.live_stores import _load_unique
from erasemap.proof_bundle import canonical_json, commitment

SCHEMA = "erasemap.completed-steps.v1"
REPORT = "erasemap.reviewed-rank.v1"


def parse_pin(pin: str) -> tuple[Ed25519PublicKey, str]:
    if not re.fullmatch("[0-9a-f]{64}-[0-9a-f]{32}", pin):
        raise ValueError("Invalid trainer pin")
    return Ed25519PublicKey.from_public_bytes(bytes.fromhex(pin[:64])), pin[65:]


def _version(version: str) -> bool:
    return (
        type(version) is str
        and 1 <= len(version) <= 120
        and version.strip() == version
        and version.isprintable()
    )


class StepRecord:
    """One event per trusted training window. Only the training service holds the key."""

    def __init__(self, key: Ed25519PrivateKey):
        self._key = key
        self._event = token_hex(16)
        self._completed = 0
        self._in_step = False
        self._snapshot: dict[str, str] | None = None
        self._ready = False
        self._sealed = False

    @property
    def pin(self) -> str:
        return self._key.public_key().public_bytes_raw().hex() + "-" + self._event

    def _start(self, *_: Any) -> None:
        if self._in_step:
            raise ValueError("Incomplete or nested optimizer call")
        self._in_step = True

    def _finish(self, *_: Any) -> None:
        if not self._in_step:
            raise ValueError("Unpaired optimizer call")
        self._in_step = False
        self._completed += 1

    def seal_state(self, version: str, monitor: Ed25519PublicKey) -> bytes:
        from erasemap.model_seal import RECORD

        if not self._ready or self._sealed or not _version(version) or not self._snapshot:
            raise ValueError("A completed instrumented checkpoint is required")
        payload = dict(
            schema=RECORD,
            event=self._event,
            copy=version,
            steps=self._completed,
            state=self._snapshot,
            monitor=monitor.public_bytes_raw().hex(),
        )
        signature = self._key.sign(canonical_json(payload)).hex()
        self._sealed = True
        return canonical_json(dict(payload, signature=signature))

    def seal(self, version: str) -> bytes:
        if not self._ready or self._sealed or self._snapshot or not _version(version):
            raise ValueError("Need one completed window and a valid version")
        payload = dict(schema=SCHEMA, event=self._event, copy=version, steps=self._completed)
        signature = self._key.sign(canonical_json(payload)).hex()
        self._sealed = True
        return canonical_json(dict(payload, signature=signature))


@contextmanager
def record_updates(
    optimizer: Any, key: Ed25519PrivateKey, *, model: Any = None, architecture: str = ""
) -> Iterator[StepRecord]:
    """Instrument a single sequential optimizer. Never seal a partial training window."""
    record = StepRecord(key)
    pre = optimizer.register_step_pre_hook(record._start)
    try:
        post = optimizer.register_step_post_hook(record._finish)
        try:
            yield record
        finally:
            post.remove()
    finally:
        pre.remove()
    if record._in_step or not 1 <= record._completed < 2**53:
        raise ValueError("Missing or incomplete optimizer steps")
    if model is None and record._completed not in (2, 3):
        raise ValueError("Expected two or three completed optimizer calls")
    if model is not None:
        from erasemap.model_seal import snapshot

        record._snapshot = snapshot(model, optimizer, architecture)
    elif architecture:
        raise ValueError("Missing model")
    record._ready = True


def open_record(text: str, pin: str, copy: str) -> dict[str, Any]:
    key, event = parse_pin(pin)
    if not 1 <= len(text) <= 4096:
        raise ValueError("Invalid event length")
    obj = json.loads(text, object_pairs_hook=_load_unique)
    if (
        type(obj) is not dict
        or set(obj) != {"schema", "event", "copy", "steps", "signature"}
        or obj["schema"] != SCHEMA
        or obj["event"] != event
        or not _version(copy)
        or obj["copy"] != copy
        or type(obj["steps"]) is not int
        or obj["steps"] not in (2, 3)
        or type(obj["signature"]) is not str
        or not re.fullmatch("[0-9a-f]{128}", obj["signature"])
    ):
        raise ValueError("Wrong event, version or update count")
    signature = obj.pop("signature")
    try:
        key.verify(bytes.fromhex(signature), canonical_json(obj))
    except InvalidSignature:
        raise ValueError("Invalid signature") from None
    return {**obj, "signature": signature}


def needs_record(report: dict[str, Any]) -> bool:
    first, second = report["ranks"]
    return bool(first["status"] != second["status"])


def reviewed(report: dict[str, Any], pin: str, text: str) -> dict[str, Any]:
    """Caller supplies a fresh server calculation or a fully rechecked offline report."""
    if report["schema"] != "erasemap.live-rank.v1" or not needs_record(report):
        raise ValueError("No unresolved decision")
    receipt = open_record(text, pin, report["copy"])
    selected = report["ranks"][receipt["steps"] - 2]
    return dict(
        schema=REPORT,
        before=report,
        record=receipt,
        pin_hash=commitment(pin),
        status=selected["status"],
        selected=selected,
    )


@dataclass(frozen=True)
class Pending:
    revision: str
    challenge: str
    pin: str
    report: dict[str, Any]

    def resolve(self, args: dict[str, str], revision: str) -> dict[str, Any]:
        if (
            self.revision != revision
            or args["revision"] != revision
            or (args["challenge"] != self.challenge)
        ):
            raise ValueError("Expired comparison")
        return reviewed(self.report, self.pin, args["record"])
