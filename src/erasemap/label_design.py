"""Plan signed-off categorical comparisons using only a bank of clean responses."""

from __future__ import annotations

import random
from collections.abc import Sequence
from itertools import combinations
from typing import Any

from erasemap.label_pairs import Brackets, Inputs, Label
from erasemap.label_policy import BUDGETS, DEPTH, matches
from erasemap.label_study import SELECTION_SEED, Ensemble


def masks(rows: Sequence[Sequence[Label]]) -> list[int]:
    """One integer per point. Bit ij is set iff this point separates i and j."""
    if len(rows) < 2 or not rows[0]:
        raise ValueError("Need responses from two or more clean continuations")
    return [
        sum(1 << j for j, (x, y) in enumerate(combinations(col, 2)) if x != y)
        for col in zip(*rows, strict=True)
    ]


def choose(cuts: Sequence[int], budget: int, cap: int) -> tuple[list[int], int]:
    if cap < 1 or not 0 < budget <= len(cuts):
        raise ValueError("Bad cap or query budget")
    selected = []
    covered = [0] * cap
    unused = set(range(len(cuts)))
    for _ in range(budget):
        i = max(
            unused, key=lambda j: ((cuts[j] & ~covered[-1]).bit_count(), cuts[j].bit_count(), -j)
        )
        unused.remove(i)
        selected.append(i)
        for level in range(cap - 1, 0, -1):
            covered[level] |= covered[level - 1] & cuts[i]
        covered[0] |= cuts[i]
    return selected, sum(x.bit_count() for x in covered)


def plan(
    clean: list[Ensemble], anchors: Inputs
) -> tuple[Inputs, list[list[int]], dict[str, list[int]], int]:
    if len(anchors) != 8:
        raise ValueError("Need four pairs")
    points: dict[tuple[float, ...], int] = {}
    sources = []
    refined = 0
    for model in clean:
        ys = model(anchors)
        ids = [j for i in range(0, len(anchors), 2) if ys[i] != ys[i + 1] for j in (i, i + 1)]
        indices = []
        if ids:
            refined += len(ids) // 2
            seg = Brackets(
                tuple(anchors[j] for j in ids), tuple(ys[j] for j in ids), (0,) * (len(ids) // 2)
            )
            for _ in range(DEPTH):
                seg = seg.refine(model)
            for x in seg.points:
                indices.append(points.setdefault(x, len(points)))
        sources.append(indices)
    bank = tuple(points)
    signatures = [model(bank) for model in clean]
    cuts = masks(signatures)
    count = min(len(bank), max(BUDGETS))
    common = list(range(len(bank)))
    random.Random(SELECTION_SEED).shuffle(common)
    rr = list(dict.fromkeys(src[i] for i in range(8) for src in sources if i < len(src)))
    order = {
        "random": common[:count],
        "round_robin": rr[:count],
        "balance": sorted(range(len(bank)), key=lambda j: -cuts[j].bit_count())[:count],
        "cap1": choose(cuts, count, 1)[0],
        "cap3": choose(cuts, count, 3)[0],
    }
    return bank, signatures, order, refined


def assess(clean: list[list[int]], stale: list[list[int]], selected: list[int]) -> dict[str, Any]:
    if not selected or len(selected) != len(set(selected)):
        raise ValueError("Duplicate probe")
    patterns = [tuple(row[i] for i in selected) for row in clean]
    bad = [tuple(row[i] for i in selected) for row in stale]
    gaps = [matches(row, patterns)["minimum"] for row in bad]
    return dict(
        unique=len(set(patterns)),
        objective=sum(
            min(3, sum(x != y for x, y in zip(a, b, strict=True)))
            for a, b in combinations(patterns, 2)
        ),
        outside=sum(x > 0 for x in gaps),
        robust=sum(x > 2 for x in gaps),
        minimum=gaps,
    )
