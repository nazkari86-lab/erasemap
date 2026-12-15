from itertools import product

import pytest

from erasemap.publication import _groups, schedule


def test_membership_allows_reordering_and_keeps_changes_from_excluded_queries():
    old = (8, 9, 7, 6, 5, 4, 0, 0)
    reordered = (9, 8, 7, 6, 3, 2, 0, 0)
    different = (8, 9, 7, 6, 5, 4, 10, 0)
    assert schedule([old] * 4, [reordered, old, different, reordered]) == {
        "groups": [[0], [1], [5], [4], [6]],
        "edges": [[5, 4]],
        "included": [0, 1, 3],
        "excluded": [2],
        "vulnerable": [0, 3],
    }


def test_cross_query_cycles_and_multiple_edges_between_components():
    edges = [(2, 0), (0, 2), (4, 1), (1, 3), (3, 4), (0, 1), (2, 3), (5, 2), (3, 6)]
    old, clean = [], []
    for u, v in edges:
        # Each row has one winner u. Switching v alone would displace it.
        a, b = [0] * 7, [0] * 7
        a[u], a[v] = 2, 1
        b[u], b[v] = 4, 3
        old.append(a)
        clean.append(b)
    plan = schedule(old, clean, 1)
    assert plan["edges"] == [list(edge) for edge in sorted(edges)]
    assert plan["groups"] == [[5], [0, 2], [1, 3, 4], [6]]
    assert plan["vulnerable"] == plan["included"] == list(range(len(edges)))
    assert schedule(old[::-1], clean[::-1], 1) == plan


def test_deep_chain_and_cycle_without_a_quadratic_score_matrix():
    n = 5000
    chain = [(i, i + 1) for i in range(n - 1)]
    assert _groups(set(range(n)), chain) == [[i] for i in range(n)]
    assert _groups(set(range(n)), [*chain, (n - 1, 0)]) == [list(range(n))]


def test_score_comparisons_preserve_precision_and_break_ties_by_id():
    assert schedule([[2.0, 3.0]], [[1.5, 2.0]], 1)["edges"] == [[0, 1]]
    assert schedule([[3.0, 2.0]], [[2.0, 1.5]], 1)["edges"] == []
    x = 10**400
    assert schedule([[x + 1, x]], [[x - 1, x - 2]], 1)["edges"] == [[1, 0]]
    assert schedule([[0, -1]], [[-0.0, -1.0]], 2)["groups"] == []
    assert schedule([[0, -1]], [[-2, 3]], 2)["groups"] == [[0], [1]]


def _leaders(scores, k):
    # A stable descending sort of IDs in natural order independently resolves ties.
    return set(sorted(range(len(scores)), key=scores.__getitem__, reverse=True)[:k])


def test_edges_match_direct_replay_for_all_three_item_schedules():
    rows = list(product(range(3), repeat=3))
    for a, b, k in product(rows, rows, (1, 2)):
        plan = schedule([a], [b], k)
        changed = [i for i in range(3) if a[i] != b[i]]
        assert sorted(i for group in plan["groups"] for i in group) == changed
        expected = _leaders(a, k)
        if _leaders(b, k) != expected:
            assert plan["excluded"] == [0]
            assert plan["included"] == plan["edges"] == plan["vulnerable"] == []
            continue
        assert plan["included"] == [0]
        assert plan["excluded"] == []
        state = list(a)
        for group in plan["groups"]:
            for item in group:
                state[item] = b[item]
            assert _leaders(state, k) == expected

        vulnerable = False
        for times in product(range(3), repeat=3):
            safe = True
            for cut in range(3):
                mixed = [b[i] if times[i] <= cut else a[i] for i in range(3)]
                if _leaders(mixed, k) != expected:
                    safe = False
                    vulnerable = True
                    break
            assert safe == all(times[u] <= times[v] for u, v in plan["edges"])
        assert plan["vulnerable"] == ([0] if vulnerable else [])


@pytest.mark.parametrize(
    ("old", "clean", "k"),
    [
        ([], [], 1),
        ([[]], [[]], 1),
        ([[1]], [[1], [2]], 1),
        ([[1], [1, 2]], [[1], [1, 2]], 1),
        ([[1]], [[1, 2]], 1),
        ([1], [1], 1),
        ([[1]], [None], 1),
        ([[1]], [[1]], 0),
        ([[1]], [[1]], 2),
        ([[1]], [[1]], True),
        ([[1]], [[1]], 1.0),
        ([[True]], [[1]], 1),
        ([[1]], [["1"]], 1),
        ([[float("inf")]], [[1]], 1),
        ([[1]], [[float("-inf")]], 1),
        ([[1]], [[float("nan")]], 1),
    ],
)
def test_invalid_inputs(old, clean, k):
    with pytest.raises(ValueError):
        schedule(old, clean, k)
