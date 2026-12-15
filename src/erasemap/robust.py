"""Exact, integer half-space tests for simultaneous fixed-radius top-k protection."""

from math import isqrt

from erasemap.publication import _groups


def _vector(seq, d):
    if (
        not isinstance(seq, (list, tuple))
        or not d
        or len(seq) != d
        or any(type(x) is not int for x in seq)
    ):
        raise ValueError("Expected nonempty equally sized integer vectors")
    return tuple(seq)


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b, strict=True))


def _distance2(a, b):
    return sum((x - y) ** 2 for x, y in zip(a, b, strict=True))


def _wins(i, j, a, b, left, right, r):
    """Strict separation on the closed ball, except permanently tied identical vectors."""
    margin = a - b
    if not r:
        return margin > 0 or (margin == 0 and i < j)
    if margin <= 0:
        return margin == 0 and i < j and left == right
    return margin**2 > r * r * _distance2(left, right)


def balls(old, clean, queries, k=5, radius=1):
    """One exact integer dot-product catalogue. Return a partial plan and coverage.

    Only certified anchor regions are protected. An excluded anchor is not a proof
    that substitution will fail. Updating a group must be indivisible to readers.
    """
    if not all(
        isinstance(arr, (tuple, list)) and arr for arr in (old, clean, queries)
    ) or not isinstance(old[0], (list, tuple)):
        raise ValueError("Missing catalogue or query")
    n, d = len(old), len(old[0])
    if (
        n != len(clean)
        or type(k) is not int
        or not 1 <= k <= n
        or type(radius) is not int
        or radius < 0
    ):
        raise ValueError("Invalid catalogue, radius or k")
    u, v = ([_vector(x, d) for x in rows] for rows in (old, clean))
    changed = {i for i in range(n) if u[i] != v[i]}
    edges = set()
    anchors = []
    excluded = []
    # Overestimate the largest possible separation. Far-apart scores need no pair test.
    bound = 2 * radius * (1 + isqrt(max(_dot(row, row) for row in u + v)))
    for qid, raw in enumerate(queries):
        q = _vector(raw, d)
        a, b = ([_dot(row, q) for row in rows] for rows in (u, v))
        leaders = sorted(range(n), key=lambda j: (-a[j], j))[:k]
        inside = set(leaders)
        floor = min(min(a[i], b[i]) for i in leaders)
        candidates = [j for j in range(n) if j not in inside and max(a[j], b[j]) + bound >= floor]
        required = set()
        reason = None
        for i in leaders:
            for j in candidates:
                if not (
                    _wins(i, j, a[i], a[j], u[i], u[j], 0)
                    and _wins(i, j, b[i], b[j], v[i], v[j], 0)
                ):
                    reason = "different_endpoints"
                    break
                if not (
                    _wins(i, j, a[i], a[j], u[i], u[j], radius)
                    and _wins(i, j, b[i], b[j], v[i], v[j], radius)
                ):
                    reason = "no_endpoint_margin"
                    break
                if not _wins(i, j, b[i], a[j], v[i], u[j], radius):
                    required.add((j, i))
                if not _wins(i, j, a[i], b[j], u[i], v[j], radius):
                    required.add((i, j))
            if reason:
                break
        if reason:
            excluded.append(dict(query=qid, reason=reason))
        else:
            anchors.append(dict(query=qid, center=list(q), leaders=sorted(inside)))
            edges.update(required)
    return dict(
        radius=radius,
        anchors=anchors,
        excluded=excluded,
        edges=[list(e) for e in sorted(edges)],
        groups=_groups(changed, sorted(edges)),
        status="PARTIAL" if excluded else "COVERED",
    )


def protected(plan, query):
    """Test exact membership of a query in a union of certified balls; None means abstain."""
    for anchor in plan["anchors"]:
        v = anchor["center"]
        if _distance2(v, _vector(query, len(v))) <= plan["radius"] ** 2:
            return anchor["leaders"]
    return None
