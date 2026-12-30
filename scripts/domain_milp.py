"""Direct binary formulation for HiGHS. No planner, quota formula or DP."""

import json
import sys
from itertools import combinations, product
from pathlib import Path

from scripts.domain_oracle import evaluate, optimum


def solve(case):
    import numpy as np
    from scipy.optimize import Bounds, LinearConstraint, milp
    from scipy.sparse import csc_matrix

    w = case["histogram"]
    n = len(w)
    zones = case["zones"]
    limits = case["host_failures"]
    budget = case["zone_failures"]
    # One binary x per possible host and checkpoint, one binary y per
    # guaranteed level k of request t. Each level earns w[t].
    x, y, cost = {}, {}, []
    for z, zone in enumerate(zones):
        for h in range(len(zone)):
            for k in range(1, n):
                x[z, h, k] = len(cost)
                cost.append(0)
    for t in range(1, n):
        for k in range(1, t + 1):
            y[t, k] = len(cost)
            cost.append(-w[t])
    if not cost:
        return 0

    row, col, values, rhs = [], [], [], []

    def add(indices, b, level=None):
        for i in indices:
            row.append(len(rhs))
            col.append(i)
            values.append(1 if level is None else -1)
        if level is not None:
            row.append(len(rhs))
            col.append(level)
            values.append(1)
        rhs.append(b)

    for z, zone in enumerate(zones):
        for h, slots in enumerate(zone):
            add([x[z, h, k] for k in range(1, n)], slots)
    # Only maximal outages are necessary by monotonicity.
    for live in combinations(range(len(zones)), max(0, len(zones) - budget)):
        choices = [
            list(combinations(range(len(zones[z])), max(0, len(zones[z]) - limits[z])))
            for z in live
        ]
        for mask in product(*choices):
            hosts = [(z, h) for z, group in zip(live, mask, strict=True) for h in group]
            for (t, k), idx in y.items():
                add([x[z, h, s] for z, h in hosts for s in range(k, t + 1)], 0, idx)

    matrix = csc_matrix((values, (row, col)), shape=(len(rhs), len(cost)))
    res = milp(
        cost,
        integrality=1,
        bounds=Bounds(0, 1),
        constraints=LinearConstraint(matrix, -np.inf, rhs),
        options={"mip_rel_gap": 0.0, "time_limit": 30.0},
    )
    if res.status != 0 or res.mip_gap > 1e-9:
        raise ValueError(f"Missing proof of optimality: {res.message}")
    score = round(-res.fun)
    if max(abs(score + res.fun), abs(score + res.mip_dual_bound)) > 1e-5:
        raise ValueError("No tight integer optimum")
    layout = [[[] for _ in zone] for zone in zones]
    for (z, h, t), i in x.items():
        if res.x[i] > 0.5:
            layout[z][h].append(t)
    if evaluate(case, layout) != score:
        raise ValueError("The solver's actual placement disagrees with its objective")
    return score


def audit(rows):
    if len(rows) != 192:
        raise ValueError("Incomplete cohort")
    answers = []
    for i, r in enumerate(rows):
        c, p = r["case"], r["plan"]
        s = evaluate(c, p["servers"])
        a = solve(c)
        b = optimum(c) if i < 128 else None
        if p["saved"] != s or s != a or (i < 128 and s != b):
            raise ValueError(f"Mismatch at {i}: {s}, {a}, {b}")
        answers.append([s, a, b])
    return answers


if __name__ == "__main__":
    print(json.dumps(audit(json.loads(Path(sys.argv[1]).read_bytes())), separators=(",", ":")))
