"""Two-stage class-only audit. No observed failure enters the planner."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from itertools import product
from typing import Any

from erasemap.label_policy import BUDGETS

Row = Sequence[int]


class Router:
    """Commit to a prefix. Rank the rest once, conditional on its reported labels."""

    def __init__(
        self,
        clean: list[list[int]],
        shadows: list[list[int]],
        classes: int,
        prefix: Row,
        tolerance: int,
    ):
        if (
            not clean
            or not clean[0]
            or not shadows
            or type(classes) is not int
            or not 2 <= classes <= 10
        ):
            raise ValueError("Expected nonempty reference and proxy banks, 2..10 classes")
        if type(tolerance) is not int or tolerance not in (0, 1):
            raise ValueError("Expected zero or one substitution")
        self.width = len(clean[0])
        self.classes = classes
        self.t = tolerance
        self.n = len(clean)
        self.clean = tuple(tuple(r) for r in clean)
        self.limit = min(max(BUDGETS), self.width)
        self.prefix = tuple(prefix)
        if (
            len(self.prefix) > min(self.limit, 3)
            or len(set(prefix)) != len(prefix)
            or any(type(j) is not int or not 0 <= j < self.width for j in prefix)
        ):
            raise ValueError("Invalid prefix")
        for row in clean + shadows:
            self._validate(row, self.width)
        self.all = (1 << self.n) - 1
        self.labels = []
        self.cuts = []
        self.proxies = []
        for col in zip(*clean, *shadows, strict=True):
            masks = [0] * classes
            for i, y in enumerate(col[: self.n]):
                masks[y] |= 1 << i
            self.labels.append(masks)
            self.cuts.append(
                sum((self.all ^ masks[y]) << (i * self.n) for i, y in enumerate(col[self.n :]))
            )
            self.proxies.append(col[self.n :])
        self.routes: dict[tuple[int, ...], tuple[int, ...]] = {}

    def _validate(self, row: Row, size: int) -> None:
        if len(row) != size or any(type(y) is not int or not 0 <= y < self.classes for y in row):
            raise ValueError("Invalid class signature")

    def _advance(self, a: int, b: int, j: int, y: int) -> tuple[int, int]:
        mask = self.labels[j][y]
        return a & mask, ((b & mask) | (a & ~mask)) if self.t else 0

    def route(self, answers: Row) -> tuple[int, ...]:
        self._validate(answers, len(self.prefix))
        key = tuple(answers)
        if key in self.routes:
            return self.routes[key]
        # Bit s*n+c represents a proxy and a permitted continuation. Each of
        # three layers represents one more disagreement still required.
        a, b = self.all, 0
        for j, y in zip(self.prefix, key, strict=True):
            a, b = self._advance(a, b, j, y)
        needs = [0, 0, 0]
        for s in range(len(self.proxies[0])):
            spent = sum(self.proxies[j][s] != y for j, y in zip(self.prefix, key, strict=True))
            if spent <= self.t:
                level = 2 * self.t - spent
                needs[level] |= a << (s * self.n)
                if b:
                    needs[level - 1] |= b << (s * self.n)
        remaining = set(range(self.width)).difference(self.prefix)
        order = list(self.prefix)
        while len(order) < self.limit:
            active = needs[0] | needs[1] | needs[2]
            j = max(
                remaining,
                key=lambda k: ((self.cuts[k] & active).bit_count(), self.cuts[k].bit_count(), -k),
            )
            order.append(j)
            remaining.remove(j)
            cut = self.cuts[j]
            needs = [
                (needs[0] & ~cut) | (needs[1] & cut),
                (needs[1] & ~cut) | (needs[2] & cut),
                needs[2] & ~cut,
            ]
        self.routes[key] = tuple(order)
        return self.routes[key]

    def run(self, query: Callable[[int], int], budget: int) -> dict[str, Any]:
        """Query a fixed classifier online. Never call it after rejection."""
        if type(budget) is not int or not 1 <= budget <= max(BUDGETS):
            raise ValueError("Invalid budget")
        a, b = self.all, 0
        answers: list[int] = []
        trace = []
        order = self.prefix
        for i in range(min(self.limit, budget)):
            if i == len(self.prefix):
                order = self.route(answers)
            j = order[i]
            y = query(j)
            self._validate([y], 1)
            answers.append(y)
            a, b = self._advance(a, b, j, y)
            trace.append(dict(point=j, label=y, left=(a | b).bit_count()))
            if not a | b:
                break
        return dict(detected=not (a | b), calls=len(trace), trace=trace)

    def guarantee(self, row: Row) -> int:
        """Smallest sufficient budget, or zero if a transcript can escape at the limit."""
        self._validate(row, self.width)
        exact = tuple(row[j] for j in self.prefix)
        worst = 0
        variants = [exact]
        if self.t:
            variants.extend(
                (*exact[:i], y, *exact[i + 1 :])
                for i, y in product(range(len(exact)), range(self.classes))
                if y != exact[i]
            )
        for key in variants:
            a, b, c = self.all, 0, 0
            # A change already spent on routing cannot also change a later answer.
            spare = self.t if key == exact else 0
            for i, j in enumerate(self.route(key), 1):
                if i <= len(key):
                    a, b = self._advance(a, b, j, key[i - 1])
                    c = 0
                else:
                    mask = self.labels[j][row[j]]
                    c = ((c & mask) | (b & ~mask)) if spare else 0
                    a, b = self._advance(a, b, j, row[j])
                if not (a | b | c):
                    worst = max(worst, i)
                    break
            else:
                return 0
        return worst
