"""Exhaustive top-k exposure for one fixed query with binary row restoration."""

import argparse
from itertools import combinations, product


def minimum(clean: tuple[int, ...], old: tuple[int, ...], k: int) -> tuple[int | None, ...]:
    """Return the fewest restored rows exposing each ID, or None if unreachable."""
    n = len(clean)
    if not 1 <= n <= 10 or len(old) != n or not 1 <= k <= n:
        raise ValueError("expected equal lengths n with 1 <= k <= n <= 10")

    ids = range(n)
    best: list[int | None] = [None] * n
    for cost in range(n + 1):
        for restored in combinations(ids, cost):
            scores = list(clean)
            for i in restored:
                scores[i] = old[i]
            order = sorted(ids, key=lambda i: (-scores[i], i))
            for i in order[:k]:
                if best[i] is None:  # Subsets arrive in increasing order of cost.
                    best[i] = cost
    return tuple(best)


def _check_pair(clean: tuple[int, ...], old: tuple[int, ...]) -> None:
    """Cross-check by counting outrankers for every binary choice, without sorting."""
    n = len(clean)
    unreachable = n + 1
    # Store the cheapest way to attain each exact rank (zero-based) for each ID.
    costs = [[unreachable] * n for _ in range(n)]
    for choices in product((0, 1), repeat=n):
        cost = sum(choices)
        scores = [(clean, old)[bit][i] for i, bit in enumerate(choices)]
        for i, score in enumerate(scores):
            rank = sum(s > score or (s == score and j < i) for j, s in enumerate(scores))
            costs[i][rank] = min(costs[i][rank], cost)

    previous = [unreachable] * n
    for k in range(1, n + 1):
        result = minimum(clean, old, k)
        for i, value in enumerate(result):
            cost = unreachable if value is None else value
            if value is not None and not 0 <= value <= n:
                raise AssertionError(("bounds", clean, old, k, i, value))
            if cost > previous[i]:
                raise AssertionError(("monotonicity", clean, old, k, i, value))
            if cost != min(costs[i][:k]):
                raise AssertionError(("rank", clean, old, k, i, value, costs[i]))
            previous[i] = cost
        if len(result) != n or result.count(0) != k:
            raise AssertionError(("clean top-k", clean, old, k, result))


def _self_test() -> None:
    examples = (
        ((-1,), (5,), 1, (0,)),
        ((7, 7, 7), (7, 7, 7), 2, (0, 0, None)),
        # ID 2 wins only when ID 0 is restored and ID 1 stays clean.
        # Restoring ID 1 alone leaves it tied with ID 0, which wins the tie.
        ((3, 0, 2), (0, 3, 2), 1, (0, 2, 1)),
        ((0, 1, -1), (1, 1, -1), 1, (1, 0, None)),
        ((3, 2, 0), (-1, -1, 1), 1, (0, 1, 2)),
        ((2,) * 9 + (0,), (0,) * 9 + (1,), 1, (*range(9), 10)),
    )
    for clean, old, k, expected in examples:
        actual = minimum(clean, old, k)
        if actual != expected:
            raise AssertionError((clean, old, k, actual, expected))

    cases = 0
    for n in range(1, 5):
        for pair in product((-1, 0, 1), repeat=2 * n):
            _check_pair(pair[:n], pair[n:])
            cases += n
    print(f"Passed {len(examples)} hand examples and {cases} exhaustive (clean, old, k) cases.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true", required=True)
    parser.parse_args()
    _self_test()
