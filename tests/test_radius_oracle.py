"""Check exact top-k answers and read optimality by exhaustive completion."""

from itertools import combinations, product

import pytest

from erasemap import bounded


def _reader(target, allowed):
    calls = []

    def read(j):
        assert j in allowed and j not in calls
        calls.append(j)
        return target[j]

    return read, calls


def _sufficient(observed, target, answers):
    # Every completion with a different answer must disagree on some observed value.
    return all(
        answer == answers[target] or any(other[j] != target[j] for j in observed)
        for other, answer in answers.items()
    )


def _check_box(scores, bounds, k):
    uncertain = [j for j, radius in enumerate(bounds) if radius]
    domains = [range(s - r, s + r + 1) for s, r in zip(scores, bounds, strict=True)]
    answers = {
        target: sorted((-score, j) for j, score in enumerate(target))[:k]
        for target in product(*domains)
    }
    for target, expected in answers.items():
        read, calls = _reader(target, uncertain)
        result = bounded.rank(scores, bounds, read, k=k)
        case = scores, bounds, k, target, calls
        assert result == expected, case
        assert _sufficient(calls, target, answers), case
        for size in range(len(calls)):
            for subset in combinations(uncertain, size):
                assert not _sufficient(subset, target, answers), (case, subset)


@pytest.mark.parametrize("k", [1, 2, 3])
def test_all_three_item_boxes(k):
    for scores in product((-1, 0, 1), repeat=3):
        for bounds in product((0, 1), repeat=3):
            _check_box(scores, bounds, k)


@pytest.mark.parametrize("k", [1, 2, 3, 4])
def test_unequal_radii(k):
    _check_box((0, 2, -1, 1), (2, 0, 1, 1), k)


def test_default_five_with_extreme_integers():
    big = 2**100
    scores = [big, big + 1, 0, -big, -big, -big - 1, -big - 1]
    bounds = [1, 0, big, 1, 0, 1, 1]
    target = [big + 1, big + 1, big, -big - 1, -big, -big, -big]
    read, calls = _reader(target, (0, 2, 3, 5))
    assert bounded.rank(scores, bounds, read) == [
        (-big - 1, 0),
        (-big - 1, 1),
        (-big, 2),
        (big, 4),
        (big, 5),
    ]
    # Item 3 could win a tie with 5. Item 6 cannot.
    assert sorted(calls) == [0, 2, 3, 5]


@pytest.mark.parametrize("invalid", [-6, 0])
def test_read_outside_inclusive_interval(invalid):
    calls = []

    def read(j):
        calls.append(j)
        return invalid

    with pytest.raises(ValueError):
        bounded.rank((-4, -3), (0, 2), read, k=1)
    assert calls == [1]


def test_four_position_integer_intervals():
    """Paper, p. 19: derive the minimum from all completions, including asymmetric bounds."""
    intervals = [(a, b) for a in range(-1, 2) for b in range(a, 2)]
    subsets = [s for n in range(5) for s in combinations(range(4), n)]
    cases = ties = 0
    for box in product(intervals, repeat=4):
        domains = [range(lo, hi + 1) for lo, hi in box]
        rankings = {
            row: sorted((-v, j) for j, v in enumerate(row)) for row in product(*domains)
        }
        uncertain = {j for j, (lo, hi) in enumerate(box) if lo != hi}
        for k in range(1, 5):
            unresolved = set(rankings)
            for subset in subsets:
                if not unresolved:
                    break
                if not uncertain.issuperset(subset):
                    continue
                # All completions are possible even if a smaller subset settled another row.
                groups = {}
                for row, order in rankings.items():
                    key = tuple(row[j] for j in subset)
                    groups.setdefault(key, set()).add(tuple(order[:k]))
                for row in list(unresolved):
                    if len(groups[tuple(row[j] for j in subset)]) != 1:
                        continue
                    read, calls = _reader(row, uncertain)
                    result = bounded._select(box, read, k)
                    assert result == rankings[row][:k]
                    assert len(calls) == len(subset)
                    cases += 1
                    ties += row.count(-result[-1][0]) > 1
                    unresolved.remove(row)
            assert not unresolved
    assert (cases, ties) == (40000, 28312)
