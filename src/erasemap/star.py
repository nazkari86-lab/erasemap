"""Exact bounded-group scheduling when each query's constraints share a pivot."""

from itertools import combinations
from math import comb

from erasemap.publication import schedule


def plan_stars(old, clean, k=5, *, capacity=1, costs=None, limit=10000):
    """Charge a whole query once, at the group containing its pivot.

    All k=1 instances, and some k>1 instances, have this property. Unlike
    branch-and-bound over queries, state count depends only on changed items.
    """
    if type(capacity) is not int or capacity < 1 or type(limit) is not int or limit < 1:
        raise ValueError("Expected positive capacity and search budget")
    base = schedule(old, clean, k)
    if costs is None:
        costs = [1] * len(old)
    if (
        not isinstance(costs, list)
        or len(costs) != len(old)
        or any(type(c) is not int or c <= 0 for c in costs)
    ):
        raise ValueError("One positive integer cost per query required")
    items = sorted(i for g in base["groups"] for i in g)
    n = len(items)
    if all(len(g) <= capacity for g in base["groups"]):
        return dict(
            status="OPTIMAL",
            capacity=capacity,
            tested=0,
            groups=base["groups"],
            cost=sum(costs[i] for i in base["excluded"]),
            optional_cost=0,
            divert=base["excluded"],
            mandatory=base["excluded"],
            direct=base["included"],
            unknown="TARGET_ONLY",
        )
    if (
        n > limit.bit_length()
        or sum(comb(n, s) << (n - s) for s in range(1, min(n, capacity) + 1)) > limit
    ):
        return dict(status="STOP", capacity=capacity, tested=0, reason="budget")
    bits = {i: 1 << j for j, i in enumerate(items)}
    stars = {i: [] for i in items}
    for q in base["vulnerable"]:
        edges = schedule([old[q]], [clean[q]], k)["edges"]
        centers = set(edges[0])
        for edge in edges[1:]:
            centers.intersection_update(edge)
        if not centers:
            return dict(status="STOP", capacity=capacity, tested=0, reason="nonstar")
        pivot = min(centers)
        need = sum(bits[u] for u, v in edges if v == pivot)
        wait = sum(bits[v] for u, v in edges if u == pivot)
        stars[pivot].append((q, need, wait))

    def wrong(group, before, after):
        for item in group:
            for q, need, wait in stars[item]:
                if need & ~after or wait & before:
                    yield q

    best = [0]
    path = [None]
    tested = 0
    for after in range(1, 1 << n):
        candidates = [i for i in items if after & bits[i]]
        value = None
        for size in range(1, min(capacity, len(candidates)) + 1):
            for group in combinations(candidates, size):
                tested += 1
                before = after ^ sum(bits[i] for i in group)
                cost = best[before] + sum(costs[q] for q in wrong(group, before, after))
                if value is None or cost < value:
                    value, step = cost, (before, group)
        best.append(value)
        path.append(step)
    groups, diverted = [], set(base["excluded"])
    state = len(best) - 1
    while state:
        before, group = path[state]
        groups.append(list(group))
        diverted.update(wrong(group, before, state))
        state = before
    return dict(
        status="OPTIMAL",
        capacity=capacity,
        tested=tested,
        groups=groups[::-1],
        cost=sum(costs[i] for i in diverted),
        optional_cost=best[-1],
        divert=sorted(diverted),
        mandatory=base["excluded"],
        direct=[i for i in base["included"] if i not in diverted],
        unknown="TARGET_ONLY",
    )
