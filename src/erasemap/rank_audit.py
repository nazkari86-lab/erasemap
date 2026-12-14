"""Tie-safe transductive outlier ranks for complete class transcripts."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Rank:
    original: int
    worst: int
    total: int
    bound: int
    minimum: int
    # Concrete alternative attaining the conservative numerator, zero-based.
    replacement: tuple[int, int] | None

    @property
    def unusual(self) -> bool:
        return 20 * self.worst <= self.total


def rank(reference: list[list[int]], observed: list[int], errors: int) -> Rank:
    """Maximum upper rank numerator across zero or one candidate substitutions."""
    if (
        type(errors) is not int
        or errors not in (0, 1)
        or type(reference) is not list
        or not 1 <= len(reference) <= 255
        or type(observed) is not list
        or not 1 <= len(observed) <= 16
        or any(
            type(row) is not list
            or len(row) != len(observed)
            or any(type(x) is not int or not 0 <= x <= 9 for x in row)
            for row in (*reference, observed)
        )
    ):
        raise ValueError("Invalid calibration transcripts")
    m = len(reference)
    counts = [[0] * 10 for _ in observed]
    for row in reference:
        for col, value in enumerate(row):
            counts[col][value] += 1
    # c is the candidate's total distance. A reference score includes its
    # distance to that same candidate, so it changes when we correct a label.
    c = sum(m - counts[j][v] for j, v in enumerate(observed))
    gaps: list[int] = []
    minimum = len(observed)
    for row in reference:
        distance = sum(x != y for x, y in zip(row, observed, strict=True))
        minimum = min(minimum, distance)
        base = sum(m - counts[j][v] for j, v in enumerate(row))
        gaps.append(c - base - distance)
    original = 1 + sum(g <= 0 for g in gaps)
    worst = original
    example = None
    total = m + 1
    bound = 1 + sum(g <= errors * total for g in gaps)
    if errors and worst < bound:
        for j, x in enumerate(observed):
            # Each unused class has identical effect, so only one is needed.
            empty = False
            for y, freq in enumerate(counts[j]):
                if y == x or (not freq and empty):
                    continue
                if not freq:
                    empty = True
                delta = counts[j][x] - freq
                n = 1 + sum(
                    gap + delta + (row[j] == y) - (row[j] == x) <= 0
                    for gap, row in zip(gaps, reference, strict=True)
                )
                if n > worst:
                    worst = n
                    example = (j, y)
                if worst == bound:
                    break
            if worst == bound:
                break
    return Rank(original, worst, total, bound, minimum, example)
