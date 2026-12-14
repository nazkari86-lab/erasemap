"""Independent exact row-span check for pair files, raw owners and included totals."""

import argparse
from functools import lru_cache
from math import gcd

Indices = tuple[int, ...]
Row = tuple[int, ...]


def exposed(order: Indices, files: Indices, raw: Indices, totals: tuple[Indices, ...]) -> Indices:
    """Return sorted owner indices whose unit vectors are in the observation span over Q."""
    n = len(order)
    # Only file slots use the permutation. Each mask stores one row in owner coordinates.
    masks = {1 << i for i in raw}
    for j in files:
        masks.add((1 << order[j]) | (1 << order[(j + 1) % n]))
    for included in totals:
        mask = 0
        for i in included:
            mask |= 1 << i
        if mask:
            masks.add(mask)
    return _span(n, tuple(sorted(masks)))


def _clear(row: Row, pivot: Row, col: int) -> Row:
    """Clear one entry by an invertible rational row operation, keeping integer entries."""
    scale, factor = pivot[col], row[col]
    if not factor:
        return row
    result = tuple(scale * x - factor * y for x, y in zip(row, pivot, strict=True))
    divisor = gcd(*result)
    if divisor > 1:
        return tuple(x // divisor for x in result)
    return result


@lru_cache(maxsize=8192)
def _span(n: int, masks: tuple[int, ...]) -> Indices:
    # Maintain a basis with a single nonzero entry in each pivot column.
    basis: dict[int, Row] = {}
    for mask in masks:
        row = tuple((mask >> i) & 1 for i in range(n))
        for col, pivot in basis.items():
            row = _clear(row, pivot, col)
        new_col = next((i for i, value in enumerate(row) if value), None)
        if new_col is None:
            continue
        for col, pivot in basis.items():
            basis[col] = _clear(pivot, row, new_col)
        basis[new_col] = row
        if len(basis) == n:
            return tuple(range(n))

    # Pivot coordinates force the coefficients of any linear combination.
    # Thus e_i is obtainable exactly when its pivot row is supported only at i.
    return tuple(i for i in sorted(basis) if basis[i].count(0) == n - 1)


def _self_test() -> None:
    order = (0, 1, 2, 3)
    cases = (
        (order, (), (), ((0, 1, 2), (0, 1)), (2,)),
        (order, (0, 1), (), ((0, 1, 2),), (0, 1, 2)),
        (order, (), (), (), ()),
        (order, (), (), ((), (2,), (2,)), (2,)),
        (order, (0,), (), ((0, 1), (1, 0), (2, 3)), ()),
        (order, (0, 1, 2, 3), (), (), ()),
        (order, (0, 1, 2, 3), (3,), (), order),
        ((2, 0, 3, 1), (3,), (1,), (), (1, 2)),
        ((2, 0, 3, 1), (1,), (), ((0, 1, 3),), (1,)),
        # Halves are required to recover all three owners from their pair sums.
        ((0, 1, 2), (0, 1, 2), (), (), (0, 1, 2)),
        (tuple(range(12)), (11,), (0,), ((0, 5, 11),), (0, 5, 11)),
    )
    for permutation, files, raw, totals, expected in cases:
        actual = exposed(permutation, files, raw, totals)
        if actual != expected:
            raise AssertionError((permutation, files, raw, totals, expected, actual))
    print(f"Passed {len(cases)} total-span checks.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true", required=True, help="run known cases")
    parser.parse_args()
    _self_test()
