"""Linear disclosure when a recipient can combine pair files and group totals."""

from __future__ import annotations

from fractions import Fraction
from functools import lru_cache

from erasemap.pair_archive import Ring, edges


def survivors(drop: Ring) -> Ring:
    return tuple(i for i in range(8) if i not in drop)


@lru_cache(maxsize=8192)
def pooled(order: Ring, files: Ring, raw: Ring, totals: tuple[Ring, ...]) -> Ring:
    """Project totals onto one alternating direction per unanchored component.

    totals contain *included* indexes. The base archive is always an even cycle.
    Each unknown component contributes one free variable. A new total pins a
    component iff removing that variable's column reduces the projected rank.
    """
    links = edges(order)
    adj: list[list[int]] = [[] for _ in order]
    for slot in files:
        a, b = links[slot]
        adj[a].append(b)
        adj[b].append(a)
    anchored: set[int] = set()
    unseen = set(order)
    free: list[dict[int, int]] = []
    while unseen:
        i = min(unseen)
        signs = {i: 1}
        stack = [i]
        while stack:
            j = stack.pop()
            for k in adj[j]:
                if k not in signs:
                    signs[k] = -signs[j]
                    stack.append(k)
        unseen.difference_update(signs)
        if signs.keys().isdisjoint(raw):
            free.append(signs)
        else:
            anchored.update(signs)
    # Each column is how a free component changes every extra observation.
    cols = [tuple(sum(s.get(i, 0) for i in t) for t in totals) for s in free]
    nonzero = [i for i, v in enumerate(cols) if any(v)]
    if len(totals) == 1:
        pinned = nonzero if len(nonzero) == 1 else []
    else:
        rank = _rank(tuple(cols[i] for i in nonzero))
        pinned = [i for i in nonzero if _rank(tuple(cols[j] for j in nonzero if j != i)) < rank]
    for i in pinned:
        anchored.update(free[i])
    return tuple(sorted(anchored))


@lru_cache(maxsize=2048)
def _rank(cols: tuple[Ring, ...]) -> int:
    span: dict[int, list[Fraction]] = {}
    for col in cols:
        v = [Fraction(x) for x in col]
        for i, base in span.items():
            if v[i]:
                v = [x - v[i] * y for x, y in zip(v, base, strict=True)]
        for i, pivot in enumerate(v):
            if pivot:
                span[i] = [x / pivot for x in v]
                break
    return len(span)
