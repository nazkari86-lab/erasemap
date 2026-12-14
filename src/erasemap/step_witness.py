"""Check one transcript against a trusted scheduler without returning the batch ID.

The scheduler is a separate trust assumption. This local adapter simulates it,
including a signature and a one-shot request. It makes no claim of secrecy.
"""

from __future__ import annotations

import secrets
from collections.abc import Callable
from dataclasses import asdict, dataclass
from threading import Lock
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from erasemap.adaptive_labels import Router
from erasemap.proof_bundle import canonical_json, commitment

DOMAIN = "erasemap.schedule.compatible.v1"


@dataclass(frozen=True)
class Check:
    context: str
    challenge: str
    transcript: str
    compatible: int
    size: int


@dataclass(frozen=True)
class Receipt:
    request: Check
    matches: bool
    signature: bytes


def message(check: Check, matches: bool) -> bytes:
    return canonical_json((DOMAIN, asdict(check), matches))


class Scheduler:
    """One receipt per pinned event. A new event needs a new external pin."""

    def __init__(self, key: Ed25519PrivateKey, context: str, size: int, index: int):
        if (
            not context
            or type(size) is not int
            or not 1 <= size <= 64
            or type(index) is not int
            or not 0 <= index < size
        ):
            raise ValueError("Invalid training event")
        self._key = key
        self._context = context
        self._size = size
        self._index = index
        self._used = False
        self._lock = Lock()

    def answer(self, q: Check) -> Receipt:
        with self._lock:
            if (
                self._used
                or q.context != self._context
                or type(q.size) is not int
                or self._size != q.size
                or type(q.compatible) is not int
                or not 0 <= q.compatible < 1 << q.size
                or not q.challenge
                or not q.transcript
            ):
                raise ValueError("Event unknown or used")
            self._used = True
        match = bool((q.compatible >> self._index) & 1)
        return Receipt(q, match, self._key.sign(message(q, match)))


def verify(expected: Check, receipt: Receipt | None, key: Ed25519PublicKey) -> str:
    if (
        not isinstance(receipt, Receipt)
        or receipt.request != expected
        or type(receipt.matches) is not bool
        or type(receipt.signature) is not bytes
        or type(expected.compatible) is not int
        or type(expected.size) is not int
        or not 1 <= expected.size <= 64
        or not 0 <= expected.compatible < 1 << expected.size
        or not expected.context
        or not expected.challenge
        or not expected.transcript
        or (receipt.matches and not expected.compatible)
        or (not receipt.matches and expected.compatible == (1 << expected.size) - 1)
    ):
        return "UNVERIFIED"
    try:
        key.verify(receipt.signature, message(expected, receipt.matches))
    except (InvalidSignature, ValueError):
        return "UNVERIFIED"
    return "INCONCLUSIVE" if receipt.matches else "INCONSISTENT"


def prepare(
    plan: Router, query: Callable[[int], int], budget: int, context: str
) -> tuple[Check, list[dict[str, int]]]:
    if not context or not 1 <= plan.n <= 64:
        raise ValueError("Missing event or unsupported menu")
    trace: list[dict[str, int]] = plan.run(query, budget)["trace"]
    compatible = sum(
        1 << i
        for i, row in enumerate(plan.clean)
        if sum(row[z["point"]] != z["label"] for z in trace) <= plan.t
    )
    return Check(
        context, secrets.token_hex(16), commitment((plan.t, budget, trace)), compatible, plan.n
    ), trace


def audit(
    plan: Router,
    query: Callable[[int], int],
    budget: int,
    context: str,
    public: Ed25519PublicKey,
    answer: Callable[[Check], Receipt | None],
) -> dict[str, Any]:
    """One final question about the *observed* transcript, not a worst-case union."""
    check, trace = prepare(plan, query, budget, context)
    try:
        reply = answer(check)
    except (OSError, ValueError):
        reply = None
    status = verify(check, reply, public)
    valid = status != "UNVERIFIED"
    return dict(
        status=status,
        trace=trace,
        remaining=check.compatible.bit_count(),
        request=asdict(check),
        request_bytes=len(canonical_json(asdict(check))),
        response_bit=reply.matches if reply and valid else None,
        signature=reply.signature.hex() if reply and valid else None,
        signature_bytes=len(reply.signature) if reply and valid else 0,
        public_key=public.public_bytes_raw().hex(),
        pin=commitment([public.public_bytes_raw().hex(), asdict(check)]).removeprefix("sha256:"),
    )


def context_for(plan: Router, run: str, probe_digest: str, budget: int) -> str:
    """Pin a trusted external event and an ordered probe/model policy before querying."""
    if not run or not probe_digest:
        raise ValueError("Missing event identity or probe binding")
    return commitment(
        (
            DOMAIN,
            run,
            probe_digest,
            plan.clean,
            plan.proxies,
            plan.prefix,
            getattr(plan, "binding", "router.v1"),
            plan.classes,
            plan.t,
            budget,
        )
    )
