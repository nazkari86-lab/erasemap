"""Recover raw sufficient statistics from count-preserving relabelings."""

import argparse
from collections.abc import Sequence
from fractions import Fraction as F

Vector = Sequence[int | F]
Matrix = Sequence[Vector]


def _solve(contrasts: Matrix, probes: Matrix) -> list[list[F]]:
    """Solve contrasts @ A = probes by exact Gauss-Jordan elimination."""
    d = len(contrasts)
    rows = [[F(x) for x in (*c, *p)] for c, p in zip(contrasts, probes, strict=True)]
    for j in range(d):
        pivot = next((i for i in range(j, d) if rows[i][j]), None)
        if pivot is None:
            raise ValueError("singular contrasts")
        rows[j], rows[pivot] = rows[pivot], rows[j]
        divisor = rows[j][j]
        rows[j] = [x / divisor for x in rows[j]]
        for i, row in enumerate(rows):
            factor = row[j]
            if i != j and factor:
                rows[i] = [x - factor * y for x, y in zip(row, rows[j], strict=True)]
    return [row[d:] for row in rows]


def recover(
    mu: Vector,
    var: Vector,
    slopes: Matrix,
    freq: Vector,
    N: int,
    probes: Matrix,
    contrasts: Matrix,
) -> tuple[tuple[F, ...], ...]:
    """Return [1 X]^T [1 X Y] for the original labels and all N augmented rows.

    Slopes and contrasts are in raw coordinates. Each variance already includes
    1/100000. Rows of probes and contrasts describe the same relabelings.
    """
    ridge = _solve(contrasts, probes)
    sums = tuple(F(N) * x for x in mu)
    counts = tuple(F(N) * p for p in freq)
    columns = tuple(zip(*slopes, strict=True))
    result = [(F(N), *sums, *counts)]
    for i, row in enumerate(ridge):
        # The centered feature-label product uses the full penalized matrix.
        xy = tuple(
            sum((a * b for a, b in zip(row, column, strict=True)), F(0)) + sums[i] * p
            for column, p in zip(columns, freq, strict=True)
        )
        row[i] -= var[i]
        xx = tuple(a + sums[i] * m for a, m in zip(row, mu, strict=True))
        result.append((sums[i], *xx, *xy))
    return tuple(result)


def _self_test() -> None:
    # Rows (1,2,A), (3,2,B), (2,5,C), (0,1,B). Swap A with C or the last B.
    q = 613126750001
    mu = (F(3, 2), F(5, 2))
    var = (F(125001, 100000), F(225001, 100000))
    slopes = (
        (F(-41250050000, q), F(60000000000, q), F(-18749950000, q)),
        (F(-16250050000, q), F(-125000200000, q), F(141250250000, q)),
    )
    freq = (F(1, 4), F(1, 2), F(1, 4))
    probes = ((1, 3), (-1, -1))
    contrasts = (
        (F(22500100000, q), F(157500300000, q)),
        (F(-82500100000, q), F(-32500100000, q)),
    )
    actual = recover(mu, var, slopes, freq, 4, probes, contrasts)
    expected = ((4, 6, 10, 1, 2, 1), (6, 14, 18, 1, 3, 2), (10, 18, 34, 2, 3, 5))
    if actual != expected or not all(isinstance(x, F) for row in actual for x in row):
        raise AssertionError(actual)

    # Two observations at 1/2 and 3/2 with opposite labels.
    half = F(1, 2)
    slope = F(50000, 75001)
    actual = recover(
        (1,), (F(25001, 100000),), ((-slope, slope),), (half, half), 2, ((1,),), ((2 * slope,),)
    )
    if actual != ((2, 2, 1, 1), (2, F(5, 2), half, F(3, 2))):
        raise AssertionError(actual)

    if _solve(((0, 2), (1, 1)), ((6, 8), (8, 7))) != [[5, 3], [3, 4]]:
        raise AssertionError("row pivot failed")
    try:
        recover(mu, var, slopes, freq, 4, ((1, 3), (2, 6)), ((1, 2), (2, 4)))
    except ValueError as error:
        if str(error) != "singular contrasts":
            raise
    else:
        raise AssertionError("accepted dependent contrast rows")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true", required=True)
    parser.parse_args()
    _self_test()
    print("Fork inverse self-test passed")
