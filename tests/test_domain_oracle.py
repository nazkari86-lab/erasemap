import pytest

from scripts.domain_oracle import evaluate, optimum

CASE = {
    "histogram": [0, 2, 1, 3],
    "zones": [[2, 1], [1]],
    "zone_failures": 1,
    "host_failures": [1, 0],
}


def test_worst_outage_can_change_with_time():
    case = {
        "histogram": [0, 2, 1],
        "zones": [[1, 1]],
        "zone_failures": 0,
        "host_failures": [1],
    }
    # Lose [1] at t=1 and [2] at t=2. A single fixed outage would score at least 2.
    assert evaluate(case, [[[1], [2]]]) == 1
    assert evaluate(case, [[[1], [1]]]) == optimum(case) == 3


def test_zone_and_host_failures_apply_together_in_every_remaining_zone():
    case = {
        "histogram": [0, 0, 0, 1],
        "zones": [[1, 1], [1, 1], [1, 1]],
        "zone_failures": 1,
        "host_failures": [1, 1, 1],
    }
    servers = [[[3], [3]], [[3], [1]], [[3], [2]]]
    # Only losing the first zone and both remaining copies of 3 can lower the score.
    assert evaluate(case, servers) == 2
    assert evaluate(dict(case, zone_failures=0), servers) == 3
    assert evaluate(dict(case, host_failures=[1, 1, 0]), servers) == 3


def test_unequal_zones_and_partially_filled_hosts():
    assert evaluate(CASE, [[[3], [3]], [[3]]]) == optimum(CASE) == 9
    assert evaluate(CASE, [[[3, 1], []], [[3]]]) == 0
    assert evaluate(dict(CASE, zone_failures=0), [[[3, 1], []], [[2]]]) == 8


def test_six_hosts_two_slots_each():
    case = {
        "histogram": [1, 1, 1, 1, 1],
        "zones": [[2, 2], [2, 2], [2, 2]],
        "zone_failures": 1,
        "host_failures": [1, 1, 1],
    }
    servers = [[[2, 3], [2, 3]], [[2, 4], [2, 4]], [[3, 4], [3, 4]]]
    assert evaluate(case, servers) == optimum(case) == 2 + 3 + 4


@pytest.mark.parametrize(
    ("weights", "quota", "f", "limit", "times", "expected"),
    [
        ([1], 2, 0, 0, [], 0),
        ([1, 1], 0, 0, 0, [], 0),
        ([1, 1], 1, 1, 0, [1], 0),
        ([1, 1], 1, 0, 1, [1], 0),
        ([1, 1], 1, 2, 2, [1], 0),
        ([4, 0, 7], 10, 0, 0, [2, 1], 14),
        ([0, 1, 10**40], 1, 0, 0, [2], 2 * 10**40),
    ],
)
def test_boundaries(weights, quota, f, limit, times, expected):
    case = {
        "histogram": weights,
        "zones": [[quota]],
        "zone_failures": f,
        "host_failures": [limit],
    }
    assert evaluate(case, [[times]]) == optimum(case) == expected


@pytest.mark.parametrize(
    "update",
    [
        {"histogram": []},
        {"histogram": [0, 0]},
        {"histogram": [1, -1]},
        {"histogram": [1, True]},
        {"histogram": [1.0]},
        {"zones": []},
        {"zones": [[]]},
        {"zones": [[-1]]},
        {"zones": [[True]]},
        {"zone_failures": -1},
        {"zone_failures": False},
        {"host_failures": [0]},
        {"host_failures": [0, -1]},
        {"host_failures": [0, 1.0]},
    ],
)
def test_invalid_case(update):
    case = CASE | update
    with pytest.raises(ValueError):
        optimum(case)
    with pytest.raises(ValueError):
        evaluate(case, [[[], []], [[]]])


@pytest.mark.parametrize(
    "servers",
    [
        None,
        [[[], []]],
        [[[]], [[]]],
        [[[], []], [[], []]],
        [[1, []], [[]]],
        [[[1, 1], []], [[]]],
        [[[], [1, 2]], [[]]],
        [[[], []], [[0]]],
        [[[], []], [[-1]]],
        [[[], []], [[4]]],
        [[[], []], [[True]]],
        [[[], []], [[1.0]]],
    ],
)
def test_invalid_placement(servers):
    with pytest.raises(ValueError):
        evaluate(CASE, servers)
