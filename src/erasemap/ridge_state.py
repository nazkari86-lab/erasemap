"""Integer sufficient statistics for fixed features and a separately served ridge head."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from math import fsum, isfinite, sqrt
from typing import TypeAlias

from erasemap.proof_bundle import commitment

SCALE = 10_000
Row: TypeAlias = tuple[int, ...]  # class (one-based), then signed quantized inputs
Matrix: TypeAlias = tuple[tuple[float, ...], ...]
Rows: TypeAlias = tuple[Row, ...]


@dataclass(frozen=True, slots=True)
class Statistics:
    """Intercept first. Last k columns contain X'Y, with X and Y both scaled."""

    values: tuple[tuple[int, ...], ...]

    def __post_init__(self) -> None:
        d = len(self.values)
        if d < 2 or not isinstance(self.values, tuple):
            raise ValueError("Need a fixed feature space")
        width = len(self.values[0])
        if width < d + 2:
            raise ValueError("Need at least two classes")
        for i, row in enumerate(self.values):
            if (
                not isinstance(row, tuple)
                or len(row) != width
                or any(type(x) is not int for x in row)
            ):
                raise ValueError("Invalid integer block")
            if row[i] < 0 or any(row[j] != self.values[j][i] for j in range(i)):
                raise ValueError("Invalid Gram matrix")
            if sum(row[d:]) != row[0]:
                raise ValueError("Targets must sum to one per row")
        if self.count <= 0 or any(v < 0 or v % SCALE**2 for v in self.values[0][d:]):
            raise ValueError("Invalid class counts")

    @property
    def count(self) -> int:
        return self.values[0][0] // SCALE**2

    @property
    def digest(self) -> str:
        return commitment(("ridge-fixed-v1", SCALE, self.values))

    @classmethod
    def from_rows(cls, rows: Iterable[Row], features: int, classes: int) -> Statistics:
        if type(features) is not int or type(classes) is not int or features < 1 or classes < 2:
            raise ValueError("Invalid model dimensions")
        d = features + 1
        total = [[0] * (d + classes) for _ in range(d)]
        for row in rows:
            if (
                len(row) != d
                or not 1 <= row[0] <= classes
                or any(type(x) is not int or abs(x) > SCALE for x in row)
            ):
                raise ValueError("Invalid fixed-point training row")
            x = (SCALE, *row[1:])
            for i, a in enumerate(x):
                part = total[i]
                for j in range(i + 1):
                    part[j] += a * x[j]
                part[features + row[0]] += a * SCALE
        for i, part in enumerate(total):
            for j in range(i):
                total[j][i] = part[j]
        return cls(tuple(tuple(block) for block in total))

    def combine(self, other: Statistics, *, subtract: bool = False) -> Statistics:
        sign = -1 if subtract else 1
        return Statistics(
            tuple(
                tuple(x + sign * y for x, y in zip(a, b, strict=True))
                for a, b in zip(self.values, other.values, strict=True)
            )
        )

    def fit(self, *, extra: tuple[tuple[float, ...], int] | None = None) -> Matrix:
        """Solve with alpha=1. An optional one-row continuation runs on a disposable fork."""
        d = len(self.values)
        w = len(self.values[0])
        a = [[v / SCALE**2 for v in row] for row in self.values]
        for i in range(1, d):
            a[i][i] += 1.0
        if extra is not None:
            x, label = extra
            if (
                len(x) != d
                or x[0] != 1
                or type(label) is not int
                or not 1 <= label <= w - d
                or not all(map(isfinite, x))
            ):
                raise ValueError("Invalid continuation row")
            for i in range(d):
                for j in range(d):
                    a[i][j] += x[i] * x[j]
                a[i][d + label - 1] += x[i]
        # Cholesky factorization and forward substitution on the augmented block.
        for i, part in enumerate(a):
            for j in range(i + 1):
                t = part[j] - fsum(part[k] * a[j][k] for k in range(j))
                if j == i:
                    if t <= 0:
                        raise ValueError("Singular normal equations")
                    part[j] = sqrt(t)
                else:
                    part[j] = t / a[j][j]
            for j in range(d, w):
                part[j] = (part[j] - fsum(part[k] * a[k][j] for k in range(i))) / part[i]
        for i in reversed(range(d)):
            for j in range(d, w):
                a[i][j] = (a[i][j] - fsum(a[k][i] * a[k][j] for k in range(i + 1, d))) / a[i][i]
        if not all(isfinite(v) for row in a for v in row):
            raise ValueError("Invalid ridge solution")
        return tuple(tuple(row[d:]) for row in a)


def gap(a: Sequence[Sequence[float]], b: Sequence[Sequence[float]]) -> float:
    diffs = [abs(x - y) for p, q in zip(a, b, strict=True) for x, y in zip(p, q, strict=True)]
    if not diffs or not all(map(isfinite, diffs)):
        raise ValueError("Invalid coefficient comparison")
    return max(diffs)


@dataclass(frozen=True, slots=True)
class Probe:
    expected: float
    measured: float
    lower_bound: float

    @property
    def deficit(self) -> float:
        return self.expected - self.measured

    @property
    def status(self) -> str:
        if abs(self.deficit) <= self.lower_bound / 4:
            return "NO_SIGNAL"
        if self.deficit >= 3 * self.lower_bound / 4:
            return "EXCESS_SIGNAL"
        return "UNVERIFIED"


def paired_probe(reference: Statistics, resumed: Statistics) -> Probe:
    """Test two independent forks from the SAME resume state at the retained feature mean.

    For the specified additive fault family, even a single extra bounded row decreases
    the contrast. A null contrast never certifies arbitrary state, see docs.
    """
    if len(resumed.values) != len(reference.values) or len(resumed.values[0]) != len(
        reference.values[0]
    ):
        raise ValueError("Incompatible resume state")
    n = reference.count
    x = tuple(v / (n * SCALE**2) for v in reference.values[0][: len(reference.values)])
    left = resumed.fit(extra=(x, 1))
    right = resumed.fit(extra=(x, 2))
    measured = fsum(v * (a[0] - b[0]) for v, a, b in zip(x, left, right, strict=True))
    features = len(x) - 1
    bound = 1 / ((n + 1) ** 2 * (1 + 1 / (n + 1) + 4 * features))
    return Probe(1 / (n + 1), measured, bound)


@dataclass(frozen=True, slots=True)
class ContinuationBasis:
    """Compare coefficient matrices locally. No gradients, probes or matrices leave the process."""

    forks: tuple[tuple[tuple[float, ...], int], ...]
    answers: tuple[Matrix, ...]

    @classmethod
    def build(cls, reference: Statistics) -> ContinuationBasis:
        size = len(reference.values)
        weights = reference.fit()
        mean = tuple(v / (reference.count * SCALE**2) for v in reference.values[0][:size])
        rows = [(mean, 1), (mean, 2)]
        for i in range(1, size):
            vec = list(mean)
            vec[i] += -0.5 if vec[i] > 0 else 0.5
            scores = [
                fsum(a * b for a, b in zip(vec, c, strict=True)) for c in zip(*weights, strict=True)
            ]
            rows.append((tuple(vec), 1 + scores.index(min(scores))))
        return cls(tuple(rows), tuple(reference.fit(extra=x) for x in rows))

    def compare(
        self, resumed: Statistics, tolerance: float
    ) -> dict[str, int | float | list[int] | None]:
        if not isfinite(tolerance) or tolerance < 0 or len(self.forks) != len(resumed.values) + 1:
            raise ValueError("Invalid comparison")
        gaps = [
            gap(target, resumed.fit(extra=row))
            for row, target in zip(self.forks, self.answers, strict=True)
        ]
        failed = [i for i, delta in enumerate(gaps, 1) if delta > tolerance]
        return {"first": failed[0] if failed else None, "failed": failed, "max_gap": max(gaps)}
