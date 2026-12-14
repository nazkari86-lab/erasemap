"""Re-fit BOTH the population standardizer and the ridge head from raw moments."""

from __future__ import annotations

from dataclasses import dataclass
from math import fsum, isfinite, sqrt

from erasemap.ridge_state import SCALE, Matrix, Rows, Statistics

EPSILON = 1e-5
PENALTY = 1.0
Vector = tuple[float, ...]


@dataclass(frozen=True)
class Head:
    center: Vector
    scale: Vector
    weights: Matrix

    def scores(self, rows: Rows) -> Matrix:
        columns = tuple(zip(*self.weights, strict=True))
        result = []
        for row in rows:
            z = (
                1.0,
                *(
                    (x / SCALE - m) / d
                    for x, m, d in zip(row[1:], self.center, self.scale, strict=True)
                ),
            )
            result.append(tuple(fsum(q * w for q, w in zip(z, c, strict=True)) for c in columns))
        return tuple(result)

    def represent(self, old: Head) -> Head:
        """Express the same function in old coordinates. Not a correction of stored state."""
        slopes = tuple(
            tuple(v * a / b for v in row)
            for row, a, b in zip(self.weights[1:], old.scale, self.scale, strict=True)
        )
        delta = tuple(
            (x - y) / s for x, y, s in zip(old.center, self.center, self.scale, strict=True)
        )
        bias = tuple(
            b + fsum(a * x for a, x in zip(delta, col, strict=True))
            for b, col in zip(self.weights[0], zip(*self.weights[1:], strict=True), strict=True)
        )
        return Head(old.center, old.scale, (bias, *slopes))


def fit(stats: Statistics) -> Head:
    block = stats.values
    d = len(block)
    k = len(block[0]) - d
    n = stats.count
    denom = SCALE * SCALE
    nz = n * denom
    mean = tuple(v / nz for v in block[0][1:d])

    def centered(i: int, j: int) -> float:
        # Remove the mean component as integers, including for the target block.
        return (nz * block[i][j] - block[0][i] * block[0][j]) / (nz * denom)

    diag = [centered(i, i) for i in range(1, d)]
    if any(x < 0 for x in diag):
        raise ValueError("Negative variance")
    scales = tuple(sqrt(x / n + EPSILON) for x in diag)
    bias = tuple(v / nz for v in block[0][d:])
    matrix = []
    for i, a in enumerate(scales, 1):
        row = [centered(i, j) / (a * b) for j, b in enumerate(scales, 1)]
        row[i - 1] += PENALTY
        row.extend(centered(i, j) / a for j in range(d, d + k))
        matrix.append(row)
    # Cholesky on the centered system. No penalty on the intercept.
    width = d - 1
    for i, row in enumerate(matrix):
        for j in range(i + 1):
            v = row[j] - fsum(row[t] * matrix[j][t] for t in range(j))
            if i == j and v <= 0:
                raise ValueError("Invalid Gram block")
            row[j] = sqrt(v) if i == j else v / matrix[j][j]
        for j in range(width, width + k):
            row[j] = (row[j] - fsum(row[t] * matrix[t][j] for t in range(i))) / row[i]
    for i in reversed(range(width)):
        row = matrix[i]
        for j in range(width, width + k):
            row[j] = (
                row[j] - fsum(matrix[t][i] * matrix[t][j] for t in range(i + 1, width))
            ) / row[i]
    weights = (bias, *(tuple(r[width:]) for r in matrix))
    if any(not isfinite(v) for r in weights for v in r):
        raise ValueError("Nonfinite coefficient")
    return Head(mean, scales, weights)
