from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from itertools import product
from random import Random

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from erasemap.adaptive_labels import Router
from erasemap.step_demo import Example
from erasemap.step_marker import conflicts_for, optimize, separated
from erasemap.step_witness import Check, Scheduler, audit, context_for, prepare, verify
from experiments.verify_step_marker import enumerate_ids
from scripts.verify_marker_optimum import optimum


def test_optimum_and_balanced_constraint():
    rng = Random(134)
    for n in range(1, 10):
        for _ in range(12):
            rows = [
                (rng.randrange(n), tuple(rng.sample(range(n), rng.randint(0, n))))
                for _ in range(rng.randrange(20))
            ]
            optimum_bits = optimize(n, rows)
            assert optimum(n, rows) == dict(
                score=optimum_bits.score, bits=list(optimum_bits.bits), ties=optimum_bits.ties
            )
            if n % 2:
                continue
            out = optimize(n, rows, balanced=True)
            codes = [(0, *x) for x in product((0, 1), repeat=n - 1) if sum(x) == n // 2]
            values = [sum(separated(rows, code)) for code in codes]
            assert out.score == max(values)
            assert out.ties == values.count(out.score)
            assert out.bits == codes[values.index(out.score)]
    assert optimize(16, [], balanced=True).ties == 6435
    for n, b, examples in (
        (0, False, []),
        (17, True, []),
        (3, True, []),
        (2, False, [(False, (1,))]),
    ):
        with pytest.raises(ValueError):
            optimize(n, examples, balanced=b)


def test_collision_union_matches_full_enumeration():
    rng = Random(23)
    for _ in range(48):
        width = rng.randrange(2, 12)
        rows = [[rng.randrange(4) for _ in range(width)] for _ in range(12)]
        for t in (0, 1):
            p = Router(rows[:4], rows[4:8], 4, [1, 0], t)
            for b in (2, 4, 16):
                for (i, ids), x in zip(conflicts_for(p, rows[-4:], b), rows[-4:], strict=True):
                    assert ids == enumerate_ids(p, x, b)[0]
                    assert i < 4
    for xs, k in ((rows, 1), ([], 2), (rows[:3], 3), ([[True]] * 4, 4)):
        with pytest.raises(ValueError):
            conflicts_for(p, xs, k)


def test_protected_transcript_and_replay():
    p = Router([[0] * 4, [1] * 4], [[1] * 4], 2, [0, 1], 0)
    key = Ed25519PrivateKey.generate()
    pub = key.public_key()
    ctx = context_for(p, "run", "probes", 4)
    q, trace = prepare(p, lambda _: 1, 4, ctx)
    assert len(trace) == 4 and q.compatible == 2
    server = Scheduler(key, ctx, 2, 0)
    for bad in [replace(q, context="other"), replace(q, size=1), replace(q, compatible=-1)]:
        with pytest.raises(ValueError):
            server.answer(bad)
    a = server.answer(q)
    assert verify(q, a, pub) == "INCONSISTENT"
    for bad in [None, replace(a, signature=b""), replace(a, matches=True), replace(a, matches=0)]:
        assert verify(q, bad, pub) == "UNVERIFIED"
    for changed in [
        replace(q, challenge="x"),
        replace(q, transcript="y"),
        replace(q, compatible=1),
    ]:
        assert verify(changed, a, pub) == "UNVERIFIED"
    assert verify(q, a, Ed25519PrivateKey.generate().public_key()) == "UNVERIFIED"
    assert audit(p, lambda _: 0, 4, ctx, pub, server.answer)["status"] == "UNVERIFIED"
    # Same bit is useless for authenticating a different request.
    assert audit(p, lambda _: 1, 4, ctx, pub, lambda _: a)["status"] == "UNVERIFIED"
    assert (
        audit(p, lambda _: 1, 4, ctx, pub, Scheduler(key, ctx, 2, 1).answer)["status"]
        == "INCONCLUSIVE"
    )
    for invalid in (None, True, -1, 2):
        with pytest.raises(ValueError):
            Scheduler(key, ctx, 2, invalid)


def test_one_request_under_concurrency():
    key = Ed25519PrivateKey.generate()
    log = Scheduler(key, "test", 2, 0)

    def attempt(i):
        try:
            return log.answer(Check("test", str(i), "trace", 1, 2)).matches
        except ValueError:
            return False

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(attempt, range(64))) == 1


def test_demo_state_and_false_alarms():
    clean = [[0] * 8, [1] * 8]
    demo = Example(
        "tag",
        "demo",
        clean,
        [[2] * 8, [3] * 8],
        [[1] * 8, [0] * 8],
        clean,
        {"shadow": [0, 1], "shadow3": [1, 2]},
    )
    base = dict(revision="tag", index="0", budget="8", criterion="robust", change="1", service="ok")
    for name in ["clean", "two", "old"]:
        result = demo.inspect(dict(base, source=name))
        assert result["status"] == ("INCONSISTENT" if name == "old" else "INCONCLUSIVE")
        assert result["comparison"] == dict(arms=2, none=0, length=0, journal=2)
        assert result["signature_bytes"] == 64
        for err in ("missing", "broken"):
            invalid = demo.inspect(dict(base, source=name, service=err))
            assert invalid["status"] == "UNVERIFIED" and invalid["response_bit"] is None
    for k, v in (("revision", "bad"), ("index", "-1"), ("criterion", "outside"), ("budget", "3")):
        with pytest.raises(ValueError):
            demo.inspect({**base, "source": "old", k: v})


def test_receipt_export_checks_out_of_band_pin():
    from erasemap.proof_bundle import canonical_json
    from scripts.verify_step_receipt import check

    p = Router([[0] * 4, [1] * 4], [[1] * 4], 2, [0, 1], 0)
    key = Ed25519PrivateKey.generate()
    report = audit(p, lambda _: 1, 4, "demo", key.public_key(), Scheduler(key, "demo", 2, 0).answer)
    obj = {k: report[k] for k in ("request", "public_key", "response_bit", "signature")}
    pin = report["pin"]
    raw = canonical_json(obj)
    assert check(raw, pin) == "INCONSISTENT"
    assert check(raw, "9" * 64) == "UNVERIFIED"
    for edit in [
        dict(response_bit=True),
        dict(signature="00"),
        dict(index=0),
        dict(request=dict(obj["request"], size=3)),
    ]:
        assert check(canonical_json({**obj, **edit}), pin) == "UNVERIFIED"
    for broken in [b"{" * 2048, b"{}", b"null", b"[1]", b'{"q":0,"q":1}', b" " * 4097]:
        assert check(broken, pin) == "UNVERIFIED"
