"""Separate trainer and verifier. Count completed optimizer calls after a restore."""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from secrets import token_hex
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from erasemap.proof_bundle import canonical_json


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


@contextmanager
def record_updates(
    optimizer: Any, key: Ed25519PrivateKey, *, model: Any, architecture: str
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
    from erasemap.model_seal import snapshot

    record._snapshot = snapshot(model, optimizer, architecture)
    record._ready = True
