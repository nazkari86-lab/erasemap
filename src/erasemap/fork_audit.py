"""Check standardized ridge recovery on disposable local copies only."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from math import ceil, cos, fsum, isfinite, pi, sqrt

from erasemap.cohort_head import Head, fit
from erasemap.pair_archive import Ring
from erasemap.pair_data import Dataset
from erasemap.ridge_state import SCALE, Matrix, Rows, Statistics

FIELDS = ("dataset", "excluded", "csv", "fault", "places")
PRECISIONS = ("full", "10", "8", "6", "4")
DESIGNS = ("C", "E", "D", "C32", "D32")
FAULTS = ("clean", "old", "quantum")


def _inverse(a: Matrix) -> Matrix:
    n = len(a)
    rows = [list(r) + [float(i == j) for j in range(n)] for i, r in enumerate(a)]
    for i in range(n):
        j = max(range(i, n), key=lambda t: abs(rows[t][i]))
        rows[i], rows[j] = rows[j], rows[i]
        p = rows[i][i]
        if not p:
            raise ArithmeticError("singular")
        v = [x / p for x in rows[i]]
        rows[i] = v
        for j, old in enumerate(rows):
            if j != i:
                rows[j] = [x - old[i] * y for x, y in zip(old, v, strict=True)]
    return tuple(tuple(row[n:]) for row in rows)


def _mul(a: Matrix, b: Matrix) -> Matrix:
    cols = tuple(zip(*b, strict=True))
    return tuple(tuple(fsum(x * y for x, y in zip(r, c, strict=True)) for c in cols) for r in a)


@dataclass(frozen=True)
class Design:
    kind: str
    repeats: int
    rows: Rows
    left: Matrix
    blocks: tuple[Statistics, ...]

    @property
    def energy(self) -> float:
        return sum(x * x for row in self.rows for x in row[1:]) * self.repeats / SCALE**2


@lru_cache(maxsize=30)
def design(d: int, k: int, kind: str) -> Design:
    if kind not in DESIGNS or not 1 <= d <= 32 or not 2 <= k <= 16:
        raise ValueError("unknown fork design")
    r = 32 if kind.endswith("32") else 1
    amp = sqrt(2 / (d + 1)) if kind == "E" else 1.0
    x = tuple(
        tuple(
            SCALE * (i == j)
            if kind.startswith("C")
            else round(SCALE * amp * cos(pi * (i + 0.5) * j / (d + 1)))
            for j in range(1, d + 1)
        )
        for i in range(d + 1)
    )
    base = tuple((k, *row) for row in x)
    center = [sum(col) / (SCALE * (d + 1)) for col in zip(*x, strict=True)]
    centered = tuple(tuple(a / SCALE - b for a, b in zip(row, center, strict=True)) for row in x)
    trans = tuple(zip(*centered, strict=True))
    left = _mul(_inverse(_mul(trans, centered)), trans)
    blocks = []
    for g in range(-1, ceil((d + 1) / (k - 1))):
        rows = tuple((i % (k - 1) + 1 if i // (k - 1) == g else k, *row) for i, row in enumerate(x))
        b = Statistics.from_rows(rows, d, k)
        for _ in range(5 if r == 32 else 0):
            b = b.combine(b)
        blocks.append(b)
    return Design(kind, r, base, left, tuple(blocks))


def replies(state: Statistics, p: Design) -> tuple[Head, ...]:
    return tuple(fit(state.combine(b)) for b in p.blocks)


def rounded(t: tuple[Head, ...], places: str) -> tuple[Head, ...]:
    if places not in PRECISIONS:
        raise ValueError("precision")
    if places == "full":
        return t
    decimals = int(places)

    def vector(row: tuple[float, ...]) -> tuple[float, ...]:
        return tuple(round(v, decimals) for v in row)

    return tuple(Head(vector(h.center), vector(h.scale), tuple(map(vector, h.weights))) for h in t)


def _solve(t: tuple[Head, ...], p: Design) -> tuple[int, Matrix | None]:
    """Reconstruct using the returned parameters and the known probe batch alone."""
    h = t[0]
    mu, sd, w = h.center, h.scale, h.weights
    d, k = len(mu), len(w[0])
    delta = t[1].weights[0][0] - w[0][0]
    if delta <= 0:
        return 0, None
    n = round(p.repeats / delta)
    keep = n - p.blocks[0].count
    effects = []
    for i in range(d + 1):
        g, col = divmod(i, k - 1)
        v = t[g + 1].weights
        effects.append(tuple((v[j][col] - w[j][col]) / p.repeats for j in range(1, d + 1)))
    if p.kind.startswith("C"):
        inv = tuple(
            tuple((effects[j + 1][i] - effects[0][i]) * sd[j] for j in range(d)) for i in range(d)
        )
    else:
        slopes = _mul(p.left, tuple(effects))
        inv = tuple(tuple(slopes[j][i] * sd[j] for j in range(d)) for i in range(d))
    try:
        a = _inverse(inv)
    except ArithmeticError:
        return keep, None
    counts = [n * v for v in w[0]]
    out = [[float(n), *(n * v for v in mu), *counts]]
    for i in range(d):
        row = [n * mu[i]]
        for j in range(d):
            row.append(sd[i] * (a[i][j] - (i == j)) * sd[j] + n * mu[i] * mu[j])
        for c in range(k):
            z = fsum(a[i][j] * w[j + 1][c] for j in range(d))
            row.append(sd[i] * z + mu[i] * counts[c])
        out.append(row)
    ans = tuple(
        tuple(x - y / SCALE**2 for x, y in zip(u, v, strict=True))
        for u, v in zip(out, p.blocks[0].values, strict=True)
    )
    if keep <= 0 or any(not isfinite(x) for row in ans for x in row):
        return keep, None
    return keep, ans


@dataclass(frozen=True)
class Score:
    count_ok: bool
    error: float | None

    @property
    def passed(self) -> bool:
        return self.count_ok and self.error is not None and self.error <= 1e-8


def score(state: Statistics, t: tuple[Head, ...], p: Design) -> Score:
    n, ans = _solve(t, p)
    if ans is None:
        return Score(n == state.count, None)
    error = max(
        abs(x - y / SCALE**2) / state.count
        for a, b in zip(ans, state.values, strict=True)
        for x, y in zip(a, b, strict=True)
    )
    return Score(n == state.count, error)


def states(data: Dataset, drop: Ring) -> tuple[Statistics, Statistics, Statistics]:
    retained = tuple(row for i, block in enumerate(data.train) if i not in drop for row in block)
    full = tuple(row for block in data.train for row in block)
    a = retained[0]
    shifted = (a[0], a[1] + (1 if a[1] < SCALE else -1), *a[2:])
    return data.block(retained), data.block(full), data.block((shifted, *retained[1:]))
