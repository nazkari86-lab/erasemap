"""Audit a fixed transcript against a complete or incomplete finite training log."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache

from erasemap.adaptive_labels import Router
from erasemap.label_shadow import shadow_plan


@dataclass(frozen=True)
class Verdict:
    status: str
    distances: list[int]
    possible: list[int]
    witness: list[int] | None


def _shortest(cuts: list[int], count: int, tolerance: int) -> list[int]:
    """Smallest evidence subset. Bit i means training path i still needs a mismatch."""
    rest = [(0, 0)] * (len(cuts) + 1)
    for j in reversed(range(len(cuts))):
        one, two = rest[j + 1]
        rest[j] = (one | cuts[j], two | (one & cuts[j]))

    @cache
    def solve(j: int, need_one: int, need_two: int) -> tuple[int, ...] | None:
        if not need_one:
            return ()
        one, two = rest[j]
        if need_one & ~one or need_two & ~two:
            return None
        skip = solve(j + 1, need_one, need_two)
        cut = cuts[j]
        take = solve(j + 1, (need_one & ~cut) | need_two, need_two & ~cut)
        if take is not None and (skip is None or len(take) + 1 <= len(skip)):
            return (j, *take)
        return skip

    need = (1 << count) - 1
    best = solve(0, need, need if tolerance else 0)
    if best is None:
        raise ValueError("No separating subset")
    return list(best)


def assess(
    observed: list[int], allowed: list[list[int]], tolerance: int, *, complete: bool
) -> Verdict:
    """Each row is a whole trajectory on the *actual* inputs requested in order."""
    if (
        type(tolerance) is not int
        or tolerance not in (0, 1)
        or type(complete) is not bool
        or type(observed) is not list
        or not 1 <= len(observed) <= 16
        or type(allowed) is not list
        or not 1 <= len(allowed) <= 256
        or any(
            type(row) is not list
            or len(row) != len(observed)
            or any(type(y) is not int or not 0 <= y < 10 for y in row)
            for row in (observed, *allowed)
        )
    ):
        raise ValueError("Invalid label matrix, tolerance or scope")
    distances = [sum(x != y for x, y in zip(row, observed, strict=True)) for row in allowed]
    possible = [i for i, d in enumerate(distances) if d <= tolerance]
    if not complete:
        return Verdict("UNVERIFIED", distances, possible, None)
    if possible:
        return Verdict("INCONCLUSIVE", distances, possible, None)
    cuts = [
        sum(1 << i for i, row in enumerate(allowed) if row[j] != y) for j, y in enumerate(observed)
    ]
    return Verdict("INCONSISTENT", distances, [], _shortest(cuts, len(allowed), tolerance))


def design(clean: list[list[int]], shadows: list[list[int]]) -> tuple[Router, list[int]]:
    """Plan from clean and retained-only simulations. Do not inspect the real fault."""
    if len(clean) != 8 or len(shadows) != 24 or len(clean[0]) < 16:
        raise ValueError("Expected eight alternatives and three banks of simulations")
    order = shadow_plan(clean, shadows)["shadow3"]
    return Router(clean, shadows, 10, order[:2], 1), order


def joint(
    case: dict[str, dict[str, list[list[int]]]],
) -> dict[str, list[list[int]]]:
    """Join on trajectory ID, never allow a different batch for each observer."""
    return {
        key: [x + z for x, z in zip(case["passive"][key], case["ordinary"][key], strict=True)]
        for key in ("clean", "shadows", "stale")
    }


def matched_pairs(observed: list[int], allowed: list[list[int]]) -> list[list[int]]:
    """Maximum disjoint pairs collapsed by the copy but separated by every allowed row."""
    if not 1 <= len(observed) <= 16 or not allowed or any(len(r) != len(observed) for r in allowed):
        raise ValueError("Expected a rectangular panel of at most 16 answers")
    edges = [
        [
            j
            for j in range(i + 1, len(observed))
            if y == observed[j] and all(row[i] != row[j] for row in allowed)
        ]
        for i, y in enumerate(observed)
    ]

    @cache
    def solve(mask: int) -> tuple[tuple[int, int], ...]:
        if mask == 0:
            return ()
        i = (mask & -mask).bit_length() - 1
        rest = mask ^ (1 << i)
        best = solve(rest)
        for j in edges[i]:
            if rest & (1 << j):
                candidate = ((i, j), *solve(rest ^ (1 << j)))
                if len(candidate) > len(best):
                    best = candidate
        return best

    return [list(p) for p in solve((1 << len(observed)) - 1)]
