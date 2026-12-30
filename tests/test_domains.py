import io
import json
from hashlib import sha256
from itertools import combinations, product

import pytest

from erasemap import domains, rollback
from erasemap.cli import main
from scripts.domain_oracle import _survivors, evaluate, optimum

BASE = dict(zones=[[4, 4], [3, 3], [2, 2]], zone_failures=1, host_failures=[1, 1, 1])


def test_obstruction_and_optimum():
    hist = [1] * 20
    plan = domains.plan(hist, **BASE)
    assert plan["points"] == [4, 8, 12, 16]
    assert evaluate(dict(histogram=hist, **BASE), plan["servers"]) == plan["saved"] == 160
    assert rollback.plan(hist, [4, 4, 3, 3, 2, 2], 4)["saved"] == 150
    bad = domains.windows([[i, i] for i in range(1, 6)], **BASE)
    assert not bad["feasible"] and len(bad["disjoint"]) == 5 and bad["servers"] is None
    assert domains.windows([], **BASE)["points"] == []


def test_every_interval_of_every_layout():
    # Includes unsaturated, asymmetric and staggered replicas.
    zones = [[2, 1], [1, 1]]
    choices = [
        [list(s) for k in range(b + 1) for s in combinations([1, 2, 3], k)]
        for zone in zones
        for b in zone
    ]
    for limits, f in product(([1, 0], [0, 1], [1, 1], [2, 1]), range(2)):
        args = dict(zones=zones, zone_failures=f, host_failures=limits)
        masks = _survivors(zones, f, limits)
        limit = domains.plan([1], **args)["capacity"]
        for hosts in product(*choices):
            points = domains.compress([hosts[:2], hosts[2:]], **args)
            assert len(points) <= limit
            for lo in (1, 2, 3):
                for hi in range(lo, 4):
                    if all(any(lo <= p <= hi for h in live for p in hosts[h]) for live in masks):
                        assert any(lo <= p <= hi for p in points)


def test_windows_against_explicit_layouts():
    zones = [[1, 1], [1, 1]]
    layouts = list(product([[], [1], [2], [3]], repeat=4))
    ranges = [[a, b] for a in range(1, 4) for b in range(a, 4)]
    for f, limits in product(range(2), ([1, 1], [0, 1])):
        masks = _survivors(zones, f, limits)
        table = [
            {
                (lo, hi)
                for lo, hi in ranges
                if all(any(lo <= p <= hi for h in live for p in hosts[h]) for live in masks)
            }
            for hosts in layouts
        ]
        for flags in product(range(2), repeat=len(ranges)):
            pairs = [p for p, flag in zip(ranges, flags, strict=True) if flag]
            result = domains.windows(pairs, zones, f, limits)
            assert result["feasible"] == any(all(tuple(p) in s for p in pairs) for s in table)
            if result["feasible"]:
                out = tuple(row for zone in result["servers"] for row in zone)
                assert all(tuple(p) in table[layouts.index(out)] for p in pairs)
            else:
                witness = result["disjoint"]
                assert len(witness) > result["capacity"]
                assert all(a[1] < b[0] for a, b in combinations(witness, 2))


def test_mixed_failures_huge_weights():
    for f, limits in product(range(3), ([0, 0], [1, 0], [1, 1], [1, 2])):
        case = dict(
            zones=[[1, 1], [1, 2]],
            zone_failures=f,
            host_failures=limits,
            histogram=[2, 0, 10**31, 5],
        )
        p = domains.plan(**case)
        assert evaluate(case, p["servers"]) == p["saved"] == optimum(case)


def test_damaged_swapped_missing_and_unsafe():
    layout = [[[1, 2, 3], [1, 2, 3]]]
    hashes = {t: sha256(bytes([t])).hexdigest() for t in (1, 2, 3)}
    attempts = []

    def read(z, h, t):
        attempts.append((h, t))
        if not h:
            raise FileNotFoundError
        return b"\x01"

    assert domains.read_before(layout, 2, read, hashes) == (1, b"\x01")
    assert attempts == [(0, 2), (1, 2), (0, 1), (1, 1)]
    assert domains.read_before(layout, 3, lambda *_: b"corrupt", hashes) == (0, None)
    assert domains.read_before(layout, 2, read, {}) == (0, None)
    with pytest.raises(ValueError):
        domains.read_before(layout, True, read, hashes)


@pytest.mark.parametrize("bad", [[[0, 1]], [[2, 1]], [[1, False]], [[1]], None])
def test_bad_windows(bad):
    with pytest.raises(ValueError):
        domains.windows(bad, **BASE)


def test_cli(monkeypatch, capsys):
    for k, v, rc in [("intervals", [[i, i] for i in range(1, 6)], 3), ("histogram", [1, 2], 0)]:
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({k: v, **BASE})))
        assert main(["domain-checkpoints"]) == rc
        assert json.loads(capsys.readouterr().out)["capacity"] == 4
    monkeypatch.setattr("sys.stdin", io.StringIO('{"zones":[],"zones":[]}'))
    assert main(["domain-checkpoints"]) == 2


def test_streamed_verified_copy(tmp_path, monkeypatch, capsys):
    root = tmp_path / "vault"
    out = tmp_path / "recovered"
    a = root / "0" / "0"
    b = root / "0" / "1"
    a.mkdir(parents=True)
    b.mkdir()
    clean = b"A" * 2000001
    (a / "3").write_bytes(b"future")
    (a / "2").write_bytes(b"broken")
    (a / "1").write_bytes(clean)
    (b / "2").symlink_to(a / "1")
    data = dict(
        zones=[[3, 1]],
        host_failures=[0],
        zone_failures=0,
        servers=[[[1, 2, 3], [2]]],
        sha256={
            "1": sha256(clean).hexdigest(),
            "2": sha256(clean).hexdigest(),
            "3": sha256(b"future").hexdigest(),
        },
    )

    def call(t):
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(data)))
        return main(
            ["restore-checkpoint", "--root", str(root), "--output", str(out), "--cutoff", str(t)]
        )

    assert call(2) == 0
    msg = json.loads(capsys.readouterr().out)
    assert msg["step"] == 1 and msg["rejected"] == [
        ["0/0/2", "digest_mismatch"],
        ["0/1/2", "unavailable"],
    ]
    assert out.read_bytes() == clean
    assert call(3) == 2 and out.read_bytes() == clean
    out.unlink()
    assert call(0) == 3 and not out.exists()
    data["sha256"] = {}
    assert call(2) == 3 and not out.exists()


def test_private_reviewer_rejects_missing_altered_and_empty_answers():
    from experiments.domain_submit import predict
    from scripts.domain_review import score, unique

    cases = [dict(zones=[[1], [1]], zone_failures=1, host_failures=[0, 0], histogram=[0, 2, 3])]
    data = json.dumps(cases).encode()
    key = sha256(data).hexdigest()
    msg = predict(data)
    assert score(cases, msg, key)["all_equal"]
    with pytest.raises(ValueError):
        score(cases, msg, "0" * 64)
    with pytest.raises(ValueError):
        score(cases, {**msg, "plans": []}, key)
    with pytest.raises(ValueError):
        score([], msg, key)
    with pytest.raises(ValueError):
        unique([("a", 1), ("a", 2)])
    msg["plans"][0]["servers"] = [[[]], [[]]]
    assert not score(cases, msg, key)["all_equal"]
    msg["plans"][0]["saved"] = 0
    assert not score(cases, msg, key)["all_equal"]


def test_uniform_information_gap():
    for q in range(1, 12):
        n = 2 * q
        hist = [1] * (q * q + 1)
        aware = domains.plan(hist, [[1] * n for _ in range(n)], 1, [1] * n)
        blind = rollback.plan(hist, [1] * (n * n), 2 * n - 1)
        assert aware["capacity"] == q * q and blind["capacity"] == q
        assert aware["saved"] == sum(range(len(hist)))
        assert sum(len(row) for z in aware["servers"] for row in z) == n * n
        assert sum(map(len, blind["servers"])) == n * n
        if q == 2:
            case = dict(
                zones=[[1] * n for _ in range(n)],
                zone_failures=1,
                host_failures=[1] * n,
                histogram=hist,
            )
            assert evaluate(case, aware["servers"]) == 10
            assert blind["saved"] == 8
