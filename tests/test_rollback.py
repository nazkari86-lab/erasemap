import io
import json
from itertools import combinations, product

import pytest

from erasemap.cli import main
from erasemap.rollback import capacity, optimal, plan


def oracle(hist, limits, failures):
    def options(limit):
        for n in range(min(len(hist) - 1, limit) + 1):
            yield from combinations(range(1, len(hist)), n)

    def value(layout):
        total = 0
        for t, mass in enumerate(hist):
            values = sorted((max([0] + [v for v in loc if v <= t]) for loc in layout), reverse=True)
            total += mass * (values[failures] if failures < len(values) else 0)
        return total

    ans = plan(hist, limits, failures)
    assert all(
        len(server) == len(set(server)) <= n
        for server, n in zip(ans["servers"], limits, strict=True)
    )
    assert value(ans["servers"]) == ans["saved"]
    return max(value(layout) for layout in product(*map(options, limits)))


def test_all_small_heterogeneous_layouts():
    for slots in combinations(range(5), 3):
        for hist in ([5, 4, 7, 0], [0, 1, 1, 1], [3, 1, 0, 20]):
            for f in range(4):
                assert plan(hist, slots, f)["saved"] == oracle(hist, slots, f)


def test_integer_hull():
    for hist in product([0, 1, 10**40], repeat=6):
        if not any(hist):
            continue
        for size in range(len(hist)):
            score, points = optimal(hist, size)
            assert len(points) <= size
            assert points == sorted(set(points))

            def benefit(layout, h=hist):
                return sum(w * max(i for i in (0, *layout) if i <= t) for t, w in enumerate(h))

            assert score == benefit(points)
            assert score == max(map(benefit, combinations(range(1, len(hist)), size)))


def test_interior_bottleneck_and_fail_safe(monkeypatch, capsys):
    assert capacity([9, 3, 3, 2], 2) == 4
    for h, s, f in [([0], [1], 0), ([1], [True], 0), ([-1], [1], 1), ([1], [], 1), ([1], [1], -1)]:
        with pytest.raises(ValueError):
            plan(h, s, f)
    data = dict(histogram=[1, 2, 3, 4], slots=[4, 1], failures=1)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(data)))
    assert main(["checkpoints"]) == 0
    answer = json.loads(capsys.readouterr().out)
    assert answer["saved"] == 14 and answer["servers"] == [[2], [2]]


def test_reproduce_solver_candidates():
    from scripts.verify_storage import OUT, cases

    reports = json.loads(OUT.read_bytes())
    for r, (h, b, f) in zip(reports, cases(), strict=True):
        got = plan(h, b, f)
        assert r == dict(
            histogram=h, slots=b, failures=f, saved=got["saved"], servers=got["servers"]
        )
