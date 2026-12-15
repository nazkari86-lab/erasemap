import io
import json
import random
from itertools import product

import pytest

from erasemap.cli import main
from erasemap.star import plan_stars
from experiments.run_divert import by_states


def cross(case, costs, cap):
    result = plan_stars(**case, capacity=cap, costs=costs)
    assert result["status"] == "OPTIMAL"
    assert result["cost"] == by_states(case, cap, costs)
    changed = [
        i
        for i in range(len(case["old"][0]))
        if any(a[i] != b[i] for a, b in zip(case["old"], case["clean"], strict=True))
    ]
    assert sorted(i for g in result["groups"] for i in g) == changed
    assert sorted(result["divert"] + result["direct"]) == list(range(len(costs)))
    assert sum(costs[i] for i in result["divert"]) == result["cost"]
    for q in result["direct"]:
        row = case["old"][q].copy()

        def winners(row):
            return set(sorted(range(len(row)), key=lambda j: -row[j])[: case["k"]])

        expected = winners(row)
        for group in result["groups"]:
            assert 0 < len(group) <= cap
            for column in group:
                row[column] = case["clean"][q][column]
            assert winners(row) == expected
    return result


def test_pivot_charges_multiple_inversions_once():
    c = dict(old=[[8, 6, 6], [6, 8, 0], [6, 0, 8]], clean=[[4, 2, 2], [2, 4, 0], [2, 0, 4]], k=1)
    assert cross(c, [3, 2, 2], 1)["divert"] == [0]
    assert cross(c, [3, 2, 2], 2)["cost"] == 2
    assert cross(c, [3, 2, 2], 3)["cost"] == 0
    assert plan_stars(**c, limit=1)["reason"] == "budget"
    for x in (False, 0, -1, 1.5):
        with pytest.raises(ValueError):
            plan_stars(**c, costs=[1, 1, x])


def test_nonstar_stops_when_conflict_requires_optimization():
    old = [[9, 9, 8, 8], [8, 8, 9, 9]]
    clean = [[3, 3, 2, 2], [2, 2, 3, 3]]
    r = plan_stars(old, clean, k=2)
    assert r["status"] == "STOP" and r["reason"] == "nonstar" and "groups" not in r
    assert plan_stars(old, clean, k=2, capacity=4)["cost"] == 0


def test_small_pivot_cases_compared_with_whole_state_oracle():
    rng = random.Random(71)
    for n, cap, _ in product(range(2, 7), range(1, 4), range(15)):
        old, clean = [], []
        for _ in range(8):
            group = rng.sample(range(n), rng.randint(2, n))
            a, b = [-1] * n, [-1] * n
            for column in group:
                a[column], b[column] = 2, 0
            a[group[0]], b[group[0]] = 3, 1
            if rng.randrange(2):
                a, b = b, a
            old.append(a)
            clean.append(b)
        old.append([0] * n)
        clean.append(list(range(n)))
        cross(dict(old=old, clean=clean, k=1), [rng.randint(1, 20) for _ in old], cap)


def test_star_cli(monkeypatch, capsys):
    monkeypatch.setattr(
        "sys.stdin", io.StringIO('{"old":[[8,6],[6,8]],"clean":[[4,2],[2,4]],"k":1,"costs":[9,2]}')
    )
    assert main(["divert", "--stars"]) == 0
    assert json.loads(capsys.readouterr().out)["divert"] == [1]
