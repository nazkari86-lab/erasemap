"""Independent normalized ridge oracle using only the Python standard library."""

import argparse
import math
import sys
from collections.abc import Sequence


def _positive(value, name):
    if type(value) not in (int, float) or not 0 < value <= sys.float_info.max:
        raise ValueError(f"{name} must be a positive finite number")
    return float(value)


def _sequence(value):
    return isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray))


def _insert(upper, row):
    """Use Givens rotations to eliminate a data row, rotating all targets with it."""
    for i, pivot in enumerate(upper):
        if row[i] == 0:
            continue
        radius = math.hypot(pivot[i], row[i])
        cosine, sine = pivot[i] / radius, row[i] / radius
        pivot[i] = radius
        for j in range(i + 1, len(row)):
            a, b = pivot[j], row[j]
            pivot[j], row[j] = cosine * a + sine * b, cosine * b - sine * a


def reference(rows, classes, penalty=1.0, epsilon=1e-5):
    """Return means, scales and weights[coefficient][class] with the intercept first."""
    if type(classes) is not int or not 2 <= classes <= 32:
        raise ValueError("expected 2..32 classes")
    penalty = _positive(penalty, "penalty")
    epsilon = _positive(epsilon, "epsilon")
    if not _sequence(rows) or not rows or not _sequence(rows[0]):
        raise ValueError("expected a nonempty sequence of rows")
    width = len(rows[0])
    if not 2 <= width <= 257:
        raise ValueError("expected 1..256 features")
    for row in rows:
        if not _sequence(row) or len(row) != width or any(type(x) is not int for x in row):
            raise ValueError("expected equal-length rows of Python integers")
        if not 1 <= row[0] <= classes or any(abs(row[j]) > 10000 for j in range(1, width)):
            raise ValueError("class or quantized feature out of range")

    # Center in integer units before division so even constant columns are exact zeros.
    n = len(rows)
    totals = [sum(row[j] for row in rows) for j in range(1, width)]
    means = tuple(total / (10000 * n) for total in totals)
    scales = tuple(
        math.sqrt(sum((n * row[j] - total) ** 2 for row in rows) / (10000**2 * n**3) + epsilon)
        for j, total in enumerate(totals, 1)
    )

    # Start with the already triangular ridge rows, leaving the intercept unpenalized.
    upper = [[0.0] * (width + classes) for _ in range(width)]
    for i in range(1, width):
        upper[i][i] = math.sqrt(penalty)
    for row in rows:
        design = [1.0]
        for j, total in enumerate(totals, 1):
            design.append((n * row[j] - total) / (10000 * n) / scales[j - 1])
        targets = [0.0] * classes
        targets[row[0] - 1] = 1.0
        _insert(upper, design + targets)

    weights = [[0.0] * classes for _ in range(width)]
    for i in reversed(range(width)):
        for k in range(classes):
            tail = math.fsum(upper[i][j] * weights[j][k] for j in range(i + 1, width))
            value = (upper[i][width + k] - tail) / upper[i][i]
            if not math.isfinite(value):
                raise ValueError("nonfinite coefficient")
            weights[i][k] = value
    return means, scales, tuple(map(tuple, weights))


def _check_weights(weights, expected):
    for actual, wanted in zip(weights, expected, strict=True):
        for a, b in zip(actual, wanted, strict=True):
            if not math.isclose(a, b, abs_tol=1e-13, rel_tol=0):
                raise AssertionError((weights, expected))


def _self_test():
    # z = (-1/2, 1/2), so each nonzero slope is (+/-1/2) / (1/2 + 2).
    means, scales, weights = reference([(1, 0, -2500), (2, 10000, -2500)], 4, 2, 0.75)
    if means != (0.5, -0.25) or scales != (1.0, math.sqrt(0.75)):
        raise AssertionError("incorrect population normalization")
    _check_weights(weights, ((0.5, 0.5, 0, 0), (-0.2, 0.2, 0, 0), (0, 0, 0, 0)))

    # Identical columns share the fitted slope equally.
    _, _, weights = reference([(1, -10000, -10000), (2, 10000, 10000)], 2)
    z = 1 / math.sqrt(1 + 1e-5)
    slope = z / (4 * z**2 + 1)
    _check_weights(weights, ((0.5, 0.5), (-slope, slope), (-slope, slope)))

    # With one observation only the unpenalized intercept can contribute.
    _, _, weights = reference([(32,) + (1234,) * 256], 32)
    _check_weights(weights, ((0,) * 31 + (1,),) + ((0,) * 32,) * 256)

    valid = [(1, 0)]
    for args in (
        ([], 2),
        ([(1,)], 2),
        ([(1,) + (0,) * 257], 2),
        ([(1, 0), (2, 1, 2)], 2),
        ([(0, 1)], 2),
        ([(True, 1)], 2),
        ([(3, 1)], 2),
        ([(1, True)], 2),
        ([(1, 1.0)], 2),
        ([(1, 10001)], 2),
        ([(1, math.nan)], 2),
        (valid, 1),
        (valid, 33),
        (valid, 2.0),
        (valid, 2, 0),
        (valid, 2, True),
        (valid, 2, 10**400),
        (valid, 2, math.inf),
        (valid, 2, 1, math.nan),
        (valid, 2, 1, 0),
        (valid, 2, 1, -1),
    ):
        try:
            reference(*args)
        except ValueError:
            continue
        raise AssertionError(f"accepted invalid input {args!r}")
    print("Normalized head self-test passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true", required=True)
    parser.parse_args()
    _self_test()
