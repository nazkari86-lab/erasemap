"""Charge each query once, remembering past violations only across ambiguous cuts."""

from itertools import combinations
from math import comb

from erasemap.publication import schedule


def plan_frontier(old, clean, k=5, *, capacity=1, costs=None, limit=100_000):
    if type(capacity) is not int or capacity < 1 or type(limit) is not int or limit < 1:
        raise ValueError("Expected positive capacity and transition limit")
    base = schedule(old, clean, k)
    if costs is None:
        costs = [1] * len(old)
    if (
        not isinstance(costs, list)
        or len(costs) != len(old)
        or any(type(c) is not int or c < 1 for c in costs)
    ):
        raise ValueError("Expected one positive integer per query")
    fixed = base["excluded"]
    items = sorted(i for g in base["groups"] for i in g)
    n = len(items)

    def finish(groups, divert, stats):
        return dict(
            status="OPTIMAL",
            capacity=capacity,
            groups=groups,
            mandatory=fixed,
            divert=sorted(divert),
            direct=[i for i in base["included"] if i not in divert],
            cost=sum(costs[i] for i in divert),
            optional_cost=sum(costs[i] for i in divert if i not in fixed),
            unknown="TARGET_ONLY",
            **stats,
        )

    if all(len(g) <= capacity for g in base["groups"]):
        return finish(base["groups"], set(fixed), dict(tested=0, states=0, width=0, shortcut=True))
    cap = min(n, capacity)
    if n > limit.bit_length() or sum(comb(n, i) << (n - i) for i in range(1, cap + 1)) > limit:
        return dict(status="STOP", reason="budget", tested=0)
    bits = {item: 1 << i for i, item in enumerate(items)}
    edges = {
        q: [(bits[i], bits[j]) for i, j in schedule([old[q]], [clean[q]], k)["edges"]]
        for q in base["vulnerable"]
    }
    # A backward crossing at an observed boundary forces payment regardless of history.
    crossing = []
    live = []
    for s in range(1 << n):
        forced = ambiguous = 0
        for q, pairs in edges.items():
            if any(v & s and not u & s for u, v in pairs):
                forced |= 1 << q
            elif any(u & s and v & s for u, v in pairs) and any(not (u | v) & s for u, v in pairs):
                ambiguous |= 1 << q
        crossing.append(forced)
        live.append(ambiguous)

    # At a fixed prefix set, all histories with the same live bits pay the
    # same future increments. Keep the cheapest such history and its parent.
    states = [{0: (0, None)}]
    tested = 0
    for t in range(1, 1 << n):
        options = {}
        available = [item for item in items if t & bits[item]]
        for size in range(1, min(len(available), cap) + 1):
            for group in combinations(available, size):
                s = t ^ sum(bits[item] for item in group)
                for history, (value, _) in states[s].items():
                    if tested >= limit:
                        return dict(status="STOP", reason="budget", tested=tested)
                    tested += 1
                    paid = crossing[s] | history
                    added = crossing[t] & ~paid
                    key = paid & live[t]
                    new = value + sum(costs[q] for q in edges if added & (1 << q))
                    if key not in options or new < options[key][0]:
                        options[key] = (new, (s, history, group, added))
        states.append(options)

    groups = []
    divert = set(fixed)
    t, key = len(states) - 1, 0
    while t:
        t, key, group, added = states[t][key][1]
        groups.append(list(group))
        divert.update(q for q in edges if added & (1 << q))
    result = finish(
        groups[::-1],
        divert,
        dict(
            tested=tested,
            states=sum(map(len, states)),
            width=max(x.bit_count() for x in live),
            shortcut=False,
        ),
    )
    if result["optional_cost"] != states[-1][0][0]:
        raise RuntimeError("Inconsistent traceback")
    return result
