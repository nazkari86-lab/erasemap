"""Minimize the cost of sending whole registered queries to the target snapshot.

The physical writer has a guaranteed per-transition visibility bound. Endpoints with
different top-k sets go to the target unconditionally. Unregistered requests must
always use the target. This module is a planner; the application must enforce routing.
"""

from heapq import heappop, heappush

from erasemap.publication import _groups, schedule


def plan(old, clean, k=5, *, capacity=1, costs=None, limit=10000):
    if type(capacity) is not int or capacity < 1 or type(limit) is not int or limit < 1:
        raise ValueError("Expected positive capacity and search budget")
    original = schedule(old, clean, k)
    if costs is None:
        costs = [1] * len(old)
    if (
        not isinstance(costs, list)
        or len(costs) != len(old)
        or any(type(x) is not int or x <= 0 for x in costs)
    ):
        raise ValueError("One positive integer cost per query required")
    # Keep query labels, even when multiple constraints have the same endpoints.
    active = {i: schedule([old[i]], [clean[i]], k)["edges"] for i in original["vulnerable"]}
    changed = {j for g in original["groups"] for j in g}
    fixed = original["excluded"]
    unavoidable = sum(costs[i] for i in fixed)
    queue = [(0, ())]
    seen = {()}
    tested = 0
    while queue and tested < limit:
        weight, removed = heappop(queue)
        tested += 1
        live = {i: e for i, e in active.items() if i not in removed}
        edges = sorted({(a, b) for pairs in live.values() for a, b in pairs})
        groups = _groups(changed, edges)
        conflict = next((set(g) for g in groups if len(g) > capacity), None)
        if conflict is None:
            forced = sorted([*fixed, *removed])
            return dict(
                status="OPTIMAL",
                capacity=capacity,
                tested=tested,
                cost=weight + unavoidable,
                optional_cost=weight,
                mandatory=fixed,
                divert=forced,
                groups=groups,
                direct=[i for i in original["included"] if i not in removed],
                unknown="TARGET_ONLY",
            )
        # At least one support of an internal edge must be withdrawn from this SCC.
        for i, pairs in live.items():
            if any(a in conflict and b in conflict for a, b in pairs):
                child = tuple(sorted((*removed, i)))
                if child not in seen:
                    seen.add(child)
                    heappush(queue, (weight + costs[i], child))
    return dict(
        status="STOP",
        tested=tested,
        capacity=capacity,
        reason="budget",
        lower_bound=unavoidable + queue[0][0] if queue else None,
    )


def command(args):
    import json
    import sys

    from erasemap.frontier import plan_frontier
    from erasemap.live_stores import _load_unique
    from erasemap.star import plan_stars

    doc = json.load(sys.stdin, object_pairs_hook=_load_unique)
    if not isinstance(doc, dict) or not {"old", "clean"} <= doc.keys() <= {
        "old",
        "clean",
        "k",
        "costs",
    }:
        raise ValueError("Expected old, clean, optional k and costs")
    solver = plan_frontier if args.frontier else plan_stars if args.stars else plan
    result = solver(**doc, capacity=args.capacity, limit=args.budget)
    print(json.dumps(result))
    return 0 if result["status"] == "OPTIMAL" else 3
