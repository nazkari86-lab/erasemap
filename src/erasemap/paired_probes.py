"""A shared confirmation query for distinct neighbouring inputs, with exact replay."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from erasemap.adaptive_labels import Router
from erasemap.label_shadow import shadow_plan
from erasemap.proof_bundle import commitment

Row = Sequence[int]


def coverable(groups: int, budget: int) -> int:
    """Exact value only for the disjoint, locally constant binary triple family."""
    if type(groups) is not int or type(budget) is not int or groups < 1 or budget < 0:
        raise ValueError("Expected positive group count and nonnegative budget")
    return min(groups, max(0, (budget - 1) // 2))


def rank(clean: list[list[int]], shadows: list[list[int]]) -> list[int]:
    """Triples are interleaved. Rank one representative per group without fault data."""
    if not clean or not clean[0] or len(clean[0]) % 3:
        raise ValueError("Expected three distinct coordinates per group")
    centers = [r[::3] for r in clean]
    return shadow_plan(centers, [r[::3] for r in shadows])["shadow"]


class Paired(Router):
    """Ask two neighbours, resolving a disagreement before starting another pair.

    Only use distances on the actual queried inputs. The majority is never
    substituted for the original observations, even for nonconstant triples.
    """

    def __init__(
        self, clean: list[list[int]], shadows: list[list[int]], classes: int, order: Row
    ) -> None:
        super().__init__(clean, shadows, classes, [], 1)
        if (
            self.width % 3
            or len(order) < min(self.width // 3, 8)
            or len(set(order)) != len(order)
            or any(type(i) is not int or not 0 <= i < self.width // 3 for i in order)
        ):
            raise ValueError("Invalid group order")
        self.order = tuple(order)
        self.binding = commitment(("paired.v1", self.order))

    def route(self, answers: Row) -> tuple[int, ...]:
        raise ValueError("Paired probes require online replay")

    def guarantee(self, row: Row) -> int:
        raise ValueError("Use worst_case for an online probe policy")

    def run(self, query: Callable[[int], int], budget: int) -> dict[str, Any]:
        if type(budget) is not int or not 1 <= budget <= 16:
            raise ValueError("Expected an integer budget in [1,16]")
        a, b = self.all, 0
        trace: list[dict[str, int]] = []
        for group in self.order:
            pair: list[int] = []
            for j in range(3 * group, 3 * group + 3):
                if len(trace) >= budget or not (a | b):
                    break
                if len(pair) == 2 and pair[0] == pair[1]:
                    break
                y = query(j)
                self._validate((y,), 1)
                pair.append(y)
                a, b = self._advance(a, b, j, y)
                trace.append(dict(point=j, label=y, left=(a | b).bit_count()))
            if len(trace) >= budget or not (a | b):
                break
        return dict(detected=not (a | b), calls=len(trace), trace=trace)

    def worst_case(self, row: Row, budget: int) -> tuple[int, int]:
        """Union of compatible IDs over all 0/1 errors, and count of trials.

        Until the first error all paths match the true trace. After spending
        it, the rest of each new path is fixed. A missing coordinate beyond an
        early rejection cannot turn that history into a compatible one.
        """
        self._validate(row, self.width)
        if type(budget) is not int or not 1 <= budget <= 16:
            raise ValueError("Invalid budget")
        primary = self.run(row.__getitem__, budget)["trace"]
        trials = 1 + (self.classes - 1) * len(primary)
        possible = 0
        for k in range(-1, len(primary)):
            original = primary[k]["label"]
            for y in range(self.classes) if k >= 0 else (-1,):
                if y == original:
                    continue
                a, b, used = self.all, 0, 0
                for group in self.order:
                    j = 3 * group
                    x = y if used == k else row[j]
                    mask = self.labels[j][x]
                    a, b = a & mask, (b & mask) | (a & ~mask)
                    used += 1
                    if used >= budget or not (a | b):
                        break
                    z = y if used == k else row[j + 1]
                    mask = self.labels[j + 1][z]
                    a, b = a & mask, (b & mask) | (a & ~mask)
                    used += 1
                    if used >= budget or not (a | b):
                        break
                    if x != z:
                        mask = self.labels[j + 2][y if used == k else row[j + 2]]
                        a, b = a & mask, (b & mask) | (a & ~mask)
                        used += 1
                        if used >= budget or not (a | b):
                            break
                possible |= a | b
        return possible, trials

