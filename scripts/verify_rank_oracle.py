"""Slow exact rank oracle for valid, equal-width rows of class labels."""

import argparse
from itertools import product


def _numerator(rows: list[list[int]]) -> int:
    """Rebuild all pairwise distances. The last row is the candidate."""
    size = len(rows)
    distances = [[0] * size for _ in rows]
    for i, left in enumerate(rows):
        for j, right in enumerate(rows):
            if i == j:
                continue
            distance = 0
            for column in range(len(left)):
                distance += left[column] != right[column]
            distances[i][j] = distance
    scores = [sum(row) for row in distances]
    return sum(score >= scores[-1] for score in scores)


def rank(
    reference: list[list[int]], candidate: list[int], errors: int = 1, classes: int = 10
) -> tuple[int, int]:
    """Return original and maximum rank numerators over len(reference) + 1."""
    original = _numerator([*reference, candidate])
    worst = original
    if errors == 1:
        for column, label in enumerate(candidate):
            for replacement in range(classes):
                if replacement == label:
                    continue
                changed = candidate.copy()
                changed[column] = replacement
                worst = max(worst, _numerator([*reference, changed]))
    return original, worst


def _check_pool(rows: list[list[int]]) -> None:
    size = len(rows)
    clean_ranks = []
    for i, candidate in enumerate(rows):
        reference = rows[:i] + rows[i + 1 :]
        original, worst = rank(reference, candidate, classes=2)
        if rank(reference, candidate, errors=0, classes=2) != (original, original):
            raise AssertionError(("zero errors", rows, i))
        if not 1 <= original <= worst <= size:
            raise AssertionError(("rank range", rows, i, original, worst))
        clean_ranks.append(original)

        expected = original
        for column in range(len(candidate)):
            observed = candidate.copy()
            observed[column] ^= 1
            raw, robust = rank(reference, observed, classes=2)
            # Undoing this flip is allowed, so the clean rank must be covered.
            if not max(original, raw) <= robust <= size:
                raise AssertionError(("single flip", rows, i, column, original, raw, robust))
            expected = max(expected, raw)
        if worst != expected:
            raise AssertionError(("maximum", rows, i, worst, expected))

    # In descending score order a tie takes the last position of its block.
    # Thus at most k candidate positions can have numerator <= k.
    for k in range(size + 1):
        if sum(value <= k for value in clean_ranks) > k:
            raise AssertionError(("finite rank bound", rows, clean_ranks, k))


def _self_test() -> None:
    if rank([[9], [9], [1]], [2]) != (2, 4):
        raise AssertionError("multiclass tie and substitution")
    if rank([[0, 0], [0, 0]], [1, 1]) != (1, 1):
        raise AssertionError("isolated candidate after one change")

    arrays = positions = flips = 0
    for width in range(1, 4):
        labels = list(product(range(2), repeat=width))
        for size in range(2, 5):
            for pool in product(labels, repeat=size):
                _check_pool([list(row) for row in pool])
                arrays += 1
                positions += size
                flips += size * width
    print(f"PASS binary arrays={arrays} candidate positions={positions} single flips={flips}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true", required=True)
    parser.parse_args()
    _self_test()
