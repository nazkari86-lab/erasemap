"""Nested probe banks for HAR and EMG, built inside the finite replay experiment."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from erasemap.adaptive_labels import Router
from erasemap.label_pairs import Inputs
from erasemap.label_shadow import shadow_plan
from erasemap.label_study import Ensemble
from erasemap.paired_probes import Paired
from erasemap.proof_bundle import commitment
from erasemap.step_marker import conflicts_for


@dataclass
class Neighbours:
    binding: str
    clean: list[list[int]]
    stale: list[list[int]]
    shadows: list[list[int]]
    order: list[int]

    @classmethod
    def build(
        cls,
        bank: Inputs,
        clean: Sequence[Ensemble],
        stale: Sequence[Ensemble],
        shadows: Sequence[Ensemble],
        order: list[int],
    ) -> Neighbours:
        # The sequence order and all inputs are from retained models only.
        points = tuple(
            tuple(v * scale for v in x) for x in bank for scale in (1.0, 1.0 - 2**-13, 1.0 + 2**-13)
        )
        if len(set(points)) != len(points):
            raise ValueError("Coincident inputs")
        legal = [m(points) for m in clean]
        proxies = [m(points) for m in shadows]
        return cls(commitment(points), legal, [m(points) for m in stale], proxies, order)

    def plan(self, mode: str) -> Router:
        if mode == "pairs":
            return Paired(self.clean, self.shadows, 6, self.order)
        if mode != "expanded":
            raise ValueError("Unknown plan")
        n = len(self.stale)
        prefix = shadow_plan(self.clean[:n], self.shadows)["shadow3"][:2]
        return Router(self.clean, self.shadows, 6, prefix, 1)

    def compare(self, budget: int) -> dict[str, Any]:
        n = len(self.stale)
        paired = Paired(self.clean, self.shadows, 6, self.order)
        expanded = self.plan("expanded")
        checked = conflicts_for(expanded, self.stale * 2, budget)[:n]
        ids = [paired.worst_case(row, budget)[0] for row in self.stale]
        fixed = [3 * j + d for j in self.order for d in range(3)][:budget]
        return dict(
            expanded=sum(i not in js for i, js in checked),
            fixed=sum(
                sum(x[j] != y[j] for j in fixed) >= 3
                for x, y in zip(self.clean[:n], self.stale, strict=True)
            ),
            pairs=sum(not (mask & (1 << i)) for i, mask in enumerate(ids)),
            without=sum(mask == 0 for mask in ids),
            steps=sum(not (mask & ((1 << n) - 1)) for mask in ids),
            groups=len(self.clean[0]) // 3,
            drifting=sum(
                len(set(row[j : j + 3])) > 1 for row in self.stale for j in range(0, len(row), 3)
            ),
        )
