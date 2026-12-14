"""Independent exhaustive check for a minimum label-gap witness."""

import sys
from itertools import combinations


def minimum(observed: list[int], allowed: list[list[int]], tolerance: int) -> list[int] | None:
    """Return the first shortest set of positions excluding every allowed row."""
    if type(tolerance) is not int or tolerance not in (0, 1):
        raise ValueError("tolerance must be 0 or 1")
    if type(observed) is not list or not 1 <= len(observed) <= 16:
        raise ValueError("expected 1..16 observed labels")
    if type(allowed) is not list or not 1 <= len(allowed) <= 256:
        raise ValueError("expected 1..256 allowed rows")
    for row in (observed, *allowed):
        if type(row) is not list or len(row) != len(observed):
            raise ValueError("each row must be a list matching the observed width")
        if any(type(x) is not int or not 0 <= x <= 9 for x in row):
            raise ValueError("labels must be integers in 0..9")

    def separates(positions: range | tuple[int, ...]) -> bool:
        return all(sum(observed[i] != row[i] for i in positions) > tolerance for row in allowed)

    full = range(len(observed))
    if not separates(full):
        return None
    for size in range(tolerance + 1, len(observed)):
        for positions in combinations(full, size):
            if separates(positions):
                return list(positions)
    return list(full)


def _self_test() -> None:
    # The two shortest witnesses are [0, 3] and [1, 2].
    tied = [[1, 1, 0, 0], [1, 0, 1, 0], [0, 1, 0, 1], [0, 0, 1, 1]]
    # Position 0 rejects four rows, but the last two rows force positions 1 and 2.
    greedy = [[1, 1, 0], [2, 1, 0], [1, 0, 1], [2, 0, 1], [0, 1, 0], [0, 0, 1]]
    for observed, allowed, t, expected in (
        ([0] * 4, tied, 0, [0, 3]),
        ([0] * 3, greedy, 0, [1, 2]),
        ([0] * 3, [[1, 1, 0], [1, 0, 1]], 1, [0, 1, 2]),
        ([0] * 16, [[9] * 16] * 256, 1, [0, 1]),
        ([9], [[0]], 0, [0]),
        ([0], [[1], [0]], 0, None),
        ([0, 0], [[1, 1], [0, 1]], 1, None),
    ):
        actual = minimum(observed, allowed, t)
        if actual != expected:
            raise AssertionError(f"expected {expected}, got {actual}")

    for args in (
        ([], [[]], 0), ([0] * 17, [[1] * 17], 0), ([0], [], 0), ([0], [[1]] * 257, 0),
        ((0,), [[1]], 0), ([0], ([1],), 0), ([0], [(1,)], 0), ([0], [[0], []], 0),
        ([False], [[1]], 0), ([0], [[0], [True]], 0), ([0.0], [[1]], 0),
        ([-1], [[1]], 0), ([0], [[10]], 0), ([0], [["1"]], 0),
        ([0], [[1]], True), ([0], [[1]], 0.0), ([0], [[1]], -1), ([0], [[1]], 2),
    ):
        try:
            minimum(*args)
        except ValueError:
            continue
        raise AssertionError(f"accepted invalid input {args!r}")


if __name__ == "__main__":
    if sys.argv[1:] != ["--self-test"]:
        raise SystemExit("usage: verify_gap_witness.py --self-test")
    _self_test()
    print("Self-test passed")
