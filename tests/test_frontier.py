import io
import json
from itertools import product

import pytest

from erasemap.cli import main
from erasemap.frontier import plan_frontier
from erasemap.publication import schedule
from erasemap.star import plan_stars
from experiments.run_divert import by_states


def example():
    # Three arcs 0->2, 1->2, 1->3 and single-arc opposing requests 3->1 and 2->0.
    # At prefix {1,3}, retaining the more expensive past enables a cheaper future.
    return dict(
        old=[[5, 7, 9, 9], [8, 9, 0, 7], [9, 8, 7, 0]],
        clean=[[1, 1, 4, 6], [8, 4, 0, 1], [4, 8, 1, 0]],
        k=2,
        costs=[3, 2, 2],
    )


def test_ambiguous_cut_and_cli(monkeypatch, capsys):
    c = example()
    r = plan_frontier(**c)
    assert r["status"] == "OPTIMAL" and r["cost"] == 3
    assert r["width"] == 1 and r["divert"] == [0]
    assert r["states"] > 16
    assert plan_stars(**c)["reason"] == "nonstar"
    assert by_states(c, 1, c["costs"]) == 3
    assert plan_frontier(**c, limit=32)["status"] == "STOP"
    assert plan_frontier(**c, limit=1)["status"] == "STOP"
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(c)))
    assert main(["divert", "--frontier"]) == 0
    assert json.loads(capsys.readouterr().out) == r


def test_validate():
    assert plan_frontier([[5]], [[5]], k=1)["groups"] == []
    assert plan_frontier([[1, 2]], [[2, 1]], k=1)["divert"] == [0]
    for key, value in (("limit", False), ("capacity", 0), ("costs", [1, True, 1]), ("costs", [])):
        with pytest.raises(ValueError):
            plan_frontier(**(example() | {key: value}))


def test_rectangle_does_not_need_a_star():
    c = dict(old=[[9, 9, 7, 7], [7, 7, 9, 9]], clean=[[4, 4, 2, 2], [2, 2, 4, 4]], k=2)
    assert plan_stars(**c)["status"] == "STOP"
    r = plan_frontier(**c)
    assert r["cost"] == 1 and r["width"] == 0 and r["states"] == 16


def test_all_bounded_rank_pairs():
    # 3^8 pairs, ties resolved by ID. No assumption about which direction dominates.
    n = 4
    patterns = set()
    for values in product(range(3), repeat=2 * n):
        r = schedule([values[:n]], [values[n:]], 2)
        if r["excluded"]:
            continue
        edges = {tuple(edge) for edge in r["edges"]}
        if not edges:
            continue
        left = {u for u, _ in edges}
        right = {v for _, v in edges}
        assert left.isdisjoint(right)
        rectangle = edges == set(product(left, right))
        cuts = []
        for mask in range(1 << n):
            s = {i for i in range(n) if mask >> i & 1}
            if any(u not in s and v in s for u, v in edges):
                continue
            if any(u in s and v in s for u, v in edges) and any(
                u not in s and v not in s for u, v in edges
            ):
                cuts.append(s)
        assert rectangle == (not cuts)
        patterns.add(rectangle)
    assert patterns == {True, False}


def test_dropping_history_can_lose():
    from experiments.forget_history import collapsed
    from experiments.history_draw import NEW, OLD, brute

    c = dict(old=OLD, clean=NEW, costs=[3, 2, 2, 5], k=2, capacity=1)
    assert plan_frontier(**c)["cost"] == brute(c) == 3
    assert collapsed(c) == 4


def test_residuals():
    from experiments.memory_witness import signatures

    for width in range(1, 7):
        assert len(set(signatures(width))) == 2**width
