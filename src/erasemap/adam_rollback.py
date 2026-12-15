"""Controlled rollback of optimizer words on disposable copies."""

from __future__ import annotations

from hashlib import sha256
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from erasemap.adam_repair import WORDS, decode, encode, issue, restore
from erasemap.adam_study import Adam
from erasemap.neural_state import SIZE, Samples, gradient

MAIN = ("clean", "weight", "distant", "burst", "paired", "step", "moments", "entire")


def inject(clean: bytes, old: bytes, owner: int, seed: int, kind: str) -> bytes:
    k = (owner * 31 + seed * 13) % (SIZE - 3)
    m, v = SIZE + k, 2 * SIZE + k
    cases = {
        "clean": (),
        "weight": (k,),
        "distant": (m, 2 * SIZE + (k + 137) % SIZE),
        "burst": tuple(range(m, m + 4)),
        "paired": (m, m + 1, v, v + 1),
        "step": (WORDS - 1,),
        "moments": tuple(range(SIZE, 3 * SIZE)),
        "entire": tuple(range(WORDS)),
        **{f"offset{j}": (m, v + j) for j in range(4)},
    }
    buf = bytearray(clean)
    for i in cases[kind]:
        buf[8 * i : 8 * i + 8] = old[8 * i : 8 * i + 8]
    return bytes(buf)


def replay(
    clean: Adam, old: Adam, batch: Samples, owner: int, seed: int, context: bytes
) -> dict[str, Any]:
    raw, prior = encode(clean), encode(old)
    key = Ed25519PrivateKey.generate()
    proof = issue(clean, context, key)
    pin = sha256(proof).digest()
    next_state = clean.advance(gradient(clean.weights, batch))
    cases = []
    for name in MAIN:
        damaged = inject(raw, prior, owner, seed, name)
        before = decode(damaged)
        result = restore(damaged, context, proof, pin, key.public_key())
        fixed = result.state
        after = fixed.advance(gradient(fixed.weights, batch)) if fixed else None
        if fixed and (encode(fixed) != raw or not after or encode(after) != encode(next_state)):
            raise ValueError("Repaired state did not match the refit")
        count = sum(damaged[i : i + 8] != raw[i : i + 8] for i in range(0, len(raw), 8))
        cases.append(
            dict(
                kind=name,
                changed=count,
                same_weights=before.weights == clean.weights,
                same_next=before.advance(gradient(before.weights, batch)).weights
                == next_state.weights,
                result="DECLINED" if not fixed else "REPAIRED" if count else "INTACT",
                corrected=len(result.changed),
                candidates=result.attempts,
                verified_next=bool(after and encode(after) == encode(next_state)),
            )
        )
    return dict(
        schema="erasemap.adam.rollback.v1",
        words=WORDS,
        size=len(raw),
        proof=len(proof),
        sha256=sha256(raw).hexdigest(),
        cases=cases,
    )
