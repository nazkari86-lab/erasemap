"""Two signed Adam probes calibrated for a relative change in a second moment."""

from __future__ import annotations

from dataclasses import replace
from math import isfinite, sqrt
from statistics import median
from typing import Any

from erasemap.adam_study import BETA1, BETA2, EPS, PROBE, RATE, Adam, denominator
from erasemap.continuation import ATOL
from erasemap.neural_state import distance

TARGET = 1e-4


def optimal_ratio(rho: float) -> float:
    """Maximize the worst gap when numerical epsilon is neglected."""
    root = float((1 + rho) ** (1 / 3))
    return root * root / (1 + root)


def scale(v: float) -> float:
    return sqrt(BETA2 * v / (1 - BETA2))


def amplitude(v: float) -> float:
    return scale(v) * sqrt(optimal_ratio(TARGET))


def multiplier(steps: int) -> float:
    t = steps + 1
    return RATE * (1 - BETA1) * sqrt((1 - BETA2**t) / (1 - BETA2)) / (1 - BETA1**t)


def margin(p: float, rho: float, e: float) -> float:
    """Dimensionless gap after eliminating the centre. Avoid reciprocal cancellation."""
    lo, hi = sqrt(1 + p), sqrt(1 + p + rho)
    return sqrt(p) * rho / ((lo + hi) * (lo + e) * (hi + e))


def interval(steps: int, rho: float) -> tuple[float, float] | None:
    """Outward estimates for scalar thresholds, granting epsilon=0 to the competitor."""
    k = multiplier(steps)

    def detectable(p: float) -> bool:
        return margin(p, rho, 0.0) * k >= ATOL * (1 - 1e-11)

    top = optimal_ratio(rho)
    if not detectable(top):
        return None
    low, high = 0.0, top
    for _ in range(70):
        mid = (low + high) / 2
        if detectable(mid):
            high = mid
        else:
            low = mid
    left = sqrt(low) * (1 - 1e-10)
    low, high = top, 1.0
    while detectable(high):
        high *= 2
    for _ in range(70):
        mid = (low + high) / 2
        if detectable(mid):
            low = mid
        else:
            high = mid
    return left, sqrt(high) * (1 + 1e-10)


def scalar_limit(steps: int, rho: float, values: list[float]) -> int:
    bounds = interval(steps, rho)
    if bounds is None:
        return 0
    left, right = bounds
    # Sorted starts already imply sorted ends. Count touching intervals in favour of scalar.
    ordered = sorted(scale(v) for v in values)
    best = first = 0
    for last, start in enumerate(ordered):
        while ordered[first] * right < start * left:
            first += 1
        best = max(best, last - first + 1)
    return best


def measure(state: Adam, rho: float = TARGET) -> dict[str, Any]:
    """Signed vector probes on two clones. Adam is separable across coordinates."""
    if not 0 < rho <= 1 or not isfinite(rho):
        raise ValueError("Expected a relative shift in (0,1]")
    values = [v for v in state.second if v > 0]
    if not values:
        raise ValueError("No positive second moment")
    mid = median(amplitude(v) for v in values)
    correction = 1 - BETA2 ** (state.steps + 1)
    k = multiplier(state.steps)

    def gap(v: float, c: float) -> float:
        normalized = (c / scale(v)) ** 2
        return k * margin(normalized, rho, EPS * sqrt(correction / (BETA2 * v)))

    def den(v: float, c: float) -> float:
        return denominator(BETA2 * v + (1 - BETA2) * c * c, correction)

    # The first moment of a hard alternative equalizes centres for this particular rule.
    # Each coordinate can be evaluated separately using one vector step per sign.
    c = tuple(amplitude(v) if v else PROBE for v in state.second)
    changed = tuple(v * (1 + rho) for v in state.second)
    aligned = tuple(
        m * den(alt, g) / den(v, g)
        for m, alt, v, g in zip(state.first, changed, state.second, c, strict=True)
    )
    other = replace(state, first=aligned, second=changed)
    observed = [0.0] * len(c)
    for direction in (1, -1):
        gradient = tuple(direction * x for x in c)
        a, b = state.advance(gradient), other.advance(gradient)
        observed = [
            max(old, abs(x - y)) for old, x, y in zip(observed, a.weights, b.weights, strict=True)
        ]
    expected = [gap(v, g) if v else 0.0 for v, g in zip(state.second, c, strict=True)]
    error = distance(observed, expected)
    if error > 1e-12 or any(
        (a > ATOL) != (b > ATOL) for a, b in zip(expected, observed, strict=True)
    ):
        raise ValueError("Signed step and margin disagree")
    result = dict(
        rho=rho,
        positive=len(values),
        skipped=len(c) - len(values),
        fixed=sum(gap(v, PROBE) > ATOL for v in values),
        median=sum(gap(v, mid) > ATOL for v in values),
        scalar_upper=scalar_limit(state.steps, rho, values),
        calibrated=sum(x > ATOL for x in observed),
        max_numeric_error=error,
    )
    if max(result["fixed"], result["median"]) > result["scalar_upper"]:
        raise ValueError("Scalar interval estimate failed")
    return result
