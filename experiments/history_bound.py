"""Tight family for keeping a single prefix. Scores, never hand-coded edges."""

import argparse
import subprocess
from itertools import permutations

from erasemap.frontier import plan_frontier
from experiments.forget_history import collapsed


def instance(r, scale, delta=1):
    if type(delta) is not int or delta not in (0, 1):
        raise ValueError("Delta must be zero or one")
    if type(r) is not int or type(scale) is not int or r < 2 or scale < 2:
        raise ValueError("Need at least two stages and scale >= 2")
    # Physical IDs 2i and 2i+1 denote the winner and outsider of stage i.
    old = [[x for j in range(r) for x in (2 * j + 2, 0)]]
    clean = [[x for j in range(r) for x in (2 * r + 2, 2 * j + 3)]]
    costs = [scale + delta]

    def rectangle(first, second, price):
        filler = sorted(set(range(2 * r)) - first - second)[: r - len(first)]
        x, y = [0] * (2 * r), [0] * (2 * r)
        for j in filler:
            x[j] = y[j] = 8
        for j in first:
            x[j], y[j] = 2, 6
        for j in second:
            x[j], y[j] = 0, 4
        old.append(x)
        clean.append(y)
        costs.append(price)

    for i in range(r):
        rectangle({2 * i + 1}, {2 * i}, scale)
    for i in range(0, 2 * r - 2, 2):
        rectangle({i, i + 1}, {i + 2, i + 3}, r * scale + 1)
    return dict(old=old, clean=clean, costs=costs, k=r, capacity=1)


def direct(case, path):
    def top(scores):
        return frozenset(sorted(range(len(scores)), key=lambda j: (-scores[j], j))[: case["k"]])

    bill = 0
    for x, y, c in zip(case["old"], case["clean"], case["costs"], strict=True):
        state = x.copy()
        desired = top(y)
        if top(x) != desired:
            raise ValueError("Endpoint drift")
        for j in path:
            state[j] = y[j]
            if top(state) != desired:
                bill += c
                break
    return bill


def check(r, scale=100, *, delta=1, exhaustive=False, z3=False):
    case = instance(r, scale, delta)
    plan = plan_frontier(**case, limit=2_000_000)
    cheap = collapsed(case)
    if plan["status"] != "OPTIMAL" or plan["width"] != 1 or plan["divert"] != [0]:
        raise ValueError(plan)
    path = tuple(j for (j,) in plan["groups"])
    if sorted(path) != list(range(2 * r)) or direct(case, path) != plan["cost"]:
        raise ValueError("Trace")
    if plan["cost"] != scale + delta or cheap != r * scale:
        raise ValueError("Bound")
    if z3:
        from scripts.blind77 import _case_shape, _smt_problem

        # Keep the preregistered encoder intact. The new cases have up to 12
        # positions, so allow 60s per check instead of the original 1s.
        code = _smt_problem(*_case_shape(case), plan["cost"])
        if code.count("(set-option :timeout 1000)") != 1:
            raise ValueError("Unexpected SMT settings")
        code = code.replace("(set-option :timeout 1000)", "(set-option :timeout 60000)")
        result = subprocess.run(
            ["z3", "-in", "-smt2"],
            input=code,
            text=True,
            capture_output=True,
            timeout=70,
            check=True,
        )
        if result.stdout.split() != ["unsat"]:
            raise ValueError("Optimum unverified: " + result.stdout)
    if exhaustive:
        if r > 4:
            raise ValueError("Exhaustive check limited to 8 positions")
        value = min(direct(case, perm) for perm in permutations(range(2 * r)))
        if value != scale + delta:
            raise ValueError("Enumeration")
    return plan["cost"], cheap, plan["width"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--enumerate", action="store_true")
    parser.add_argument("--z3", action="store_true")
    opt = parser.parse_args()
    print("stages  delta  exact  collapsed  history_width")
    for n in range(2, 7):
        for d in (0, 1):
            print(n, d, *check(n, delta=d, exhaustive=opt.enumerate and n <= 4, z3=opt.z3))
