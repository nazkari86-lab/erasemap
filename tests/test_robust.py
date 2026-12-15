import io
import json
import random
from itertools import product

import pytest

from erasemap.cli import main
from erasemap.robust import balls, protected


def test_an_edge_is_needed_only_away_from_the_anchor():
    old, new = [[8, 0], [6, 0]], [[7, 4], [5, 4]]
    assert not balls(old, new, [[2, 0]], 1, 0)["edges"]
    plan = balls(old, new, [[2, 0]], 1, 1)
    assert plan["groups"] == [[1], [0]]
    assert protected(plan, [2, -1]) == [0]
    assert protected(plan, [2, -2]) is None
    assert 7 * 2 - 4 < 6 * 2


def test_exact_margin_ties_and_change():
    tied = [[1], [1]]
    assert balls(tied, tied, [[0]], 1, 1)["status"] == "COVERED"
    a = [[1], [0]]
    assert balls(a, a, [[1]], 1, 1)["status"] == "COVERED"
    assert balls(a[::-1], a[::-1], [[1]], 1, 1)["excluded"][0]["reason"] == "no_endpoint_margin"
    # Margin exactly 75 at centre and 0 on the boundary. Lower ID survives.
    assert balls([[3, 0], [0, 0]], [[3, 4], [0, 4]], [[25, 0]], 1, 15)["edges"] == []
    assert balls([[0, 0], [3, 0]], [[0, 4], [3, 4]], [[25, 0]], 1, 15)["groups"] == [[0, 1]]
    assert balls(a, a[::-1], [[2]], 1, 1)["status"] == "PARTIAL"
    assert protected(balls(a, a, [[0]], 1, 0), [0]) == [0]


def test_integer_grid_replay_and_union():
    rng = random.Random(773)
    n = 0
    for _ in range(180):

        def draw(size):
            return [[rng.randint(-9, 9), rng.randint(-9, 9)] for _ in range(size)]

        a, b = draw(5), draw(5)
        plan = balls(a, b, draw(8), 2, 2)
        for anchor in plan["anchors"]:
            for dx, dy in product(range(-2, 3), repeat=2):
                if dx * dx + dy * dy > 4:
                    continue
                n += 1
                x, y = anchor["center"]
                x += dx
                y += dy
                expect = protected(plan, [x, y])
                state = list(a)
                for group in [[], *plan["groups"]]:
                    for i in group:
                        state[i] = b[i]
                    scores = [(-x * u - y * v, i) for i, (u, v) in enumerate(state)]
                    assert sorted(i for _, i in sorted(scores)[:2]) == expect == anchor["leaders"]
                assert state == b
    assert n > 100


@pytest.mark.parametrize("bad", [{}, [[True]], [[1.0]], [], None, [[1, 2]]])
def test_bad_input(bad):
    with pytest.raises(ValueError):
        balls([[1]], [[1]], bad, 1, 0)


def test_cli(monkeypatch, capsys):
    def call(text):
        monkeypatch.setattr("sys.stdin", io.StringIO(text))
        return main(["regions", "--radius", "1"])

    raw = dict(old=[[1], [0]], clean=[[2], [1]], queries=[[3]], k=1, check=[[4], [9]])
    assert call(json.dumps(raw)) == 3
    assert json.loads(capsys.readouterr().out)["checks"] == [[0], None]
    assert call('{"old": [],"old":[]}') == 2
