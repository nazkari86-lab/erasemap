import io
import json

import pytest

from erasemap.cli import main
from erasemap.divert import plan
from experiments.run_divert import by_states


def test_shared_label_and_duplicate_constraints():
    old = [[8, 6], [6, 8], [6, 8], [0, 1]]
    new = [[4, 2], [2, 4], [2, 4], [2, 0]]
    res = plan(old, new, 1, costs=[5, 2, 2, 10])
    assert res["direct"] == [0] and res["divert"] == [1, 2, 3] and res["cost"] == 14
    assert res["unknown"] == "TARGET_ONLY" and res["mandatory"] == [3]
    assert res["groups"] == [[1], [0]]
    assert plan(old, new, 1, capacity=2)["divert"] == [3]
    assert plan(old, new, 1)["divert"] == [0, 3]
    stop = plan(old, new, 1, limit=1)
    assert stop["status"] == "STOP" and "groups" not in stop and stop["lower_bound"] <= 2


def test_whole_query_with_multiple_edges():
    case = dict(old=[[8, 6, 6], [6, 8, 0], [6, 0, 8]], clean=[[4, 2, 2], [2, 4, 0], [2, 0, 4]], k=1)
    assert plan(**case)["divert"] == [0]
    for costs in [[1, 1, 1], [5, 2, 1], [4, 9, 7]]:
        for cap in (1, 2, 3):
            assert plan(**case, capacity=cap, costs=costs)["cost"] == by_states(case, cap, costs)


def test_ties_no_changes_wrong_types_and_cli(monkeypatch, capsys):
    assert plan([[2, 3]], [[1, 2]], 1)["groups"] == [[0], [1]]
    assert plan([[4, 3, 0]], [[2, 1, 0]], 2)["divert"] == []
    assert plan([[1]], [[1]], 1)["groups"] == []
    for bad in ([], [True], [1.5], [0], [-1], [1, 2]):
        with pytest.raises(ValueError):
            plan([[1]], [[2]], 1, costs=bad)
    for bad in (False, 0, -1, 3.5):
        with pytest.raises(ValueError):
            plan([[1]], [[1]], 1, capacity=bad)
    monkeypatch.setattr(
        "sys.stdin", io.StringIO('{"old":[[8,6],[6,8]],"clean":[[4,2],[2,4]],"k":1}')
    )
    assert main(["divert"]) == 0
    assert json.loads(capsys.readouterr().out)["cost"] == 1


def test_feedback_arc_embedding():
    # Even for width > 1 a whole cycle of B copies must stay together.
    # Budget 1, hence two copies of each internal constraint suffice.
    for width in (1, 2, 3):
        old, clean = [], []

        def edge(i, j, width=width, old=old, clean=clean):
            a, b = [-1] * (3 * width), [-1] * (3 * width)
            a[i], a[j], b[i], b[j] = 2, 3, 0, 1
            old.append(a)
            clean.append(b)

        for start in range(0, 3 * width, width):
            edge(start, (start + width) % (3 * width))
            if width > 1:
                for i in range(width):
                    for _ in range(2):
                        edge(start + i, start + (i + 1) % width)
        result = plan(old, clean, k=1, capacity=width)
        assert result["cost"] == 1 and len(result["groups"]) == 3
        assert result["divert"][0] % (1 if width == 1 else 1 + 2 * width) == 0
