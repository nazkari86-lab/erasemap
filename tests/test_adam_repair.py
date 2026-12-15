import itertools
import json
import random
from hashlib import sha256

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from erasemap.adam_repair import (
    LIMIT,
    WORDS,
    P,
    decode,
    encode,
    issue,
    patch,
    powers,
    proposals,
    restore,
)
from erasemap.adam_study import Adam
from erasemap.model_seal import evaluate, observation
from erasemap.proof_bundle import commitment
from erasemap.step_record import StepRecord
from scripts.verify_model_seal import verify
from scripts.verify_repair_oracle import candidates


def test_two_symbols_and_windows_against_exhaustive_list():
    rng = random.Random(272)
    prime = 11
    for n in range(4, 10):
        for _ in range(25):
            row = tuple(rng.randrange(prime) for _ in range(n))
            expected = tuple(rng.randrange(prime) for _ in range(4))
            d = tuple(
                (v - sum(x * i**j for i, x in enumerate(row, 1))) % prime
                for j, v in enumerate(expected)
            )
            want = candidates(row, expected, prime, 2)
            got = set()
            for changes in proposals(d, n, "union", prime=prime):
                y = list(row)
                for i, diff in changes:
                    y[i] = (y[i] + diff) % prime
                got.add(tuple(y))
            assert got == want
    for indices in itertools.combinations(range(1, 10), 2):
        for a, b in ((1, -1), (1, 3), (5, 7)):
            d = tuple((a * indices[0] ** j + b * indices[1] ** j) % prime for j in range(4))
            x, y = indices
            assert list(proposals(d, 9, "sparse", prime=prime)) == [
                ((x - 1, a), (y - 1, b % prime))
            ]


def test_binary_repair_wrong_pin_and_large_change():
    state = Adam.initial(17, 0)
    raw = encode(state)
    key = Ed25519PrivateKey.generate()
    ctx = b"pinned event"
    sig = issue(state, ctx, key)
    pin = sha256(sig).digest()
    for changes in [
        ((0, 1),),
        ((12, P - 1), (900, 1)),
        tuple((i, 2) for i in range(WORDS - 4, WORDS)),
        ((306, 1), (307, 2), (612, 3), (613, 4)),
    ]:
        bad = patch(raw, changes)
        result = restore(bad, ctx, sig, pin, key.public_key())
        assert encode(result.state) == raw
        assert result.changed == tuple(i for i, _ in changes)
    assert decode(raw) == state and len(raw) == 7352 and len(sig) == 164
    assert restore(b"\xff" * len(raw), ctx, sig, pin, key.public_key()).state is None
    assert restore(raw, ctx, sig, pin, key.public_key()).attempts == 0
    assert patch(bytes(8), ((0, LIMIT),)) is None
    altered = sig[:-1] + bytes([sig[-1] ^ 1])
    for e, p, t in (
        (sig, pin, b"other"),
        (altered, sha256(altered).digest(), ctx),
        (sig, b"", ctx),
    ):
        with pytest.raises(ValueError):
            restore(raw, t, e, p, key.public_key())
    with pytest.raises(ValueError):
        restore(raw[:-1], ctx, sig, pin, key.public_key())
    with pytest.raises(ValueError):
        powers(raw[:-1])
    with pytest.raises(ValueError):
        decode(raw[:-1])


def example():
    key = Ed25519PrivateKey.generate()
    monitor = Ed25519PrivateKey.generate()
    event = StepRecord(key)
    ref = dict(model="0" * 64, optimizer="1" * 64, layout="2" * 64)
    event._ready = True
    event._completed = 2
    event._snapshot = ref
    with pytest.raises(ValueError):
        event.seal("copy")
    record = json.loads(event.seal_state("copy", monitor.public_key()))
    with pytest.raises(ValueError):
        event.seal_state("copy", monitor.public_key())
    return event.pin, record, ref, monitor


def test_state_binding_and_offline_tampering():
    pin, ref, state, key = example()
    nonce = "a" * 64
    xs = [[0.0], [1.0]]
    digest = commitment(xs)
    for part in ["model", "layout", "optimizer", None]:
        seen = observation(
            key, "copy", nonce, xs, [0, 1], state if part is None else {**state, part: "9" * 64}
        )
        result = evaluate(ref, seen, pin, nonce, digest, 2)
        assert result["changed"] == ([part] if part else [])
        assert verify(json.dumps(result).encode(), pin, "0\n1", nonce) == result["status"]
        for k, v in [("status", "SAFE"), ("changed", ["fake"]), ("extra", True)]:
            with pytest.raises(ValueError):
                verify(json.dumps({**result, k: v}).encode(), pin, "0\n1")
        for k, v in [
            ("nonce", "b" * 64),
            ("predictions", [1, 0]),
            ("predictions", [0, True]),
            ("state", dict(state, extra="a" * 64)),
            ("model_version", "different"),
            ("signature", "f" * 128),
            ("input_digest", "sha256:" + "7" * 64),
        ]:
            with pytest.raises(ValueError):
                evaluate(ref, {**seen, k: v}, pin, nonce, digest, 2)
        with pytest.raises(ValueError):
            evaluate(dict(ref, steps=3), seen, pin, nonce, digest, 2)
        with pytest.raises(ValueError):
            evaluate(ref, seen, pin, "b" * 64, digest, 2)
        with pytest.raises(ValueError):
            evaluate(ref, seen, example()[0], nonce, digest, 2)
    with pytest.raises(ValueError):
        observation(key, "copy", nonce, xs, [True, 1], state)
