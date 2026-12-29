"""Exact checkpoint planning with per-server quotas and request-dependent outages.

Index t counts completed training steps before the first affected batch.
A copy at t can serve requests whose first affected batch has index >= t.
The initial state is always available. Copies have equal size.
"""

from collections import deque


def _integer(n):
    return type(n) is int and n >= 0


def capacity(slots, failures):
    """Tight number of distinct fully protected intermediate checkpoints."""
    if (
        not isinstance(slots, (tuple, list))
        or not slots
        or not all(map(_integer, slots))
        or not _integer(failures)
    ):
        raise ValueError("Expected nonnegative integer capacities and failure count")
    if failures >= len(slots):
        return 0
    total = sum(slots)
    bound = total // (failures + 1)
    for i, count in enumerate(sorted(slots, reverse=True)[:failures]):
        total -= count
        bound = min(bound, total // (failures - i))
    return bound


def _line(value, x):
    a, b = value
    return a * x + b


def _redundant(left, middle, right):
    # All slopes strictly increase. Avoid floating-point intersections.
    i, a = left
    j, b = middle
    k, c = right
    return (a - b) * (k - j) >= (b - c) * (j - i)


def optimal(histogram, budget):
    """Return (total saved steps, checkpoints) using exact integer weights.

    A stage finalizes a checkpoint at t. Its incremental saving over its
    predecessor a is (t-a) * survival[t]. Slopes a and arguments -survival[t]
    both increase, so a deque suffices. Only possible first occurrences matter.
    """
    if (
        not isinstance(histogram, (list, tuple))
        or not histogram
        or not all(map(_integer, histogram))
        or not any(histogram)
        or not _integer(budget)
    ):
        raise ValueError("Expected nonzero, nonnegative integer histogram and budget")
    weights = {i: w for i, w in enumerate(histogram) if w and i}
    if budget >= len(weights):
        return sum(i * w for i, w in weights.items()), list(weights)
    if not budget:
        return 0, []
    previous = {0: 0}
    parents = []
    for _ in range(budget):
        hull = deque()
        current, back = {}, {}
        if 0 in previous:
            hull.append((0, 0))
        survival = sum(weights.values())
        for t, mass in weights.items():
            x = -survival
            while len(hull) >= 2 and _line(hull[1], x) >= _line(hull[0], x):
                hull.popleft()
            if hull:
                current[t] = t * survival + _line(hull[0], x)
                back[t] = hull[0][0]
            if t in previous:
                candidate = (t, previous[t])
                while len(hull) >= 2 and _redundant(hull[-2], hull[-1], candidate):
                    hull.pop()
                hull.append(candidate)
            survival -= mass
        parents.append(back)
        previous = current
    best = max(previous, key=previous.get)
    points = []
    t = best
    for back in reversed(parents):
        points.append(t)
        t = back[t]
    return previous[best], points[::-1]


def plan(histogram, slots, failures):
    count = capacity(slots, failures)
    saved, points = optimal(histogram, count)
    servers = [[] for _ in slots]
    if points:
        end = len(points) * (failures + 1)
        offset = 0
        for i, bound in enumerate(slots):
            for _ in range(min(len(points), bound, end - offset)):
                servers[i].append(points[offset % len(points)])
                offset += 1
        if offset != end:
            raise RuntimeError("Infeasible replication")
    total = sum(histogram)
    return dict(
        capacity=count,
        points=points,
        servers=servers,
        saved=saved,
        replay=len(histogram) * total - saved,
        weight=total,
    )
