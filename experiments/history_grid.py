"""Evaluate every cost vector and column tie-break on one four-row construction."""

import argparse
import json
from itertools import permutations, product

from experiments.history_draw import NEW, OLD, D


def all_prices():
    for a, b, c, d in product(range(1, 18), repeat=4):
        yield (
            0,
            a,
            b,
            a + b,
            c,
            a + c,
            b + c,
            a + b + c,
            d,
            a + d,
            b + d,
            a + b + d,
            c + d,
            a + c + d,
            b + c + d,
            a + b + c + d,
        )


def model(order):
    # A complete permutation of physical IDs also sets the lexical order of prefixes.
    risk = []
    for cut in range(16):
        penalties = 0
        for i, (x, y) in enumerate(zip(OLD, NEW, strict=True)):

            def winners(mask, x=x, y=y):
                def rank(j):
                    u = order[j]
                    return (-(y if mask >> j & 1 else x)[u], j)

                return set(sorted(range(4), key=rank)[:2])

            if winners(0) != winners(cut):
                penalties |= 1 << i
        risk.append(penalties)
    # Each prefix of given length has a unique lexicographic code in base 4.
    steps = [(risk[m], [(m ^ (1 << j), j) for j in range(4) if (m >> j) & 1]) for m in range(1, 16)]
    possible = set()
    for path in permutations(range(4)):
        cut = mask = 0
        for j in path:
            cut |= 1 << j
            mask |= risk[cut]
        possible.add(mask)
    return steps, possible


def evaluate():
    total = worse = true_cost = cheap_cost = max_gap = strict = tie = 0
    hist = []
    for order in permutations(range(4)):
        steps, possible = model(order)
        if (
            1 not in possible
            or 6 not in possible
            or any(not (u & 1 or (u & 6) == 6) for u in possible)
        ):
            raise ValueError("Unexpected ordering constraints")
        bad = 0
        for price in all_prices():
            exact = min(price[1], price[6])
            best = [(0, 0)]
            for risk, incoming in steps:
                low = (100, 100, 100)
                for prev, j in incoming:
                    history, code = best[prev]
                    m = history | risk
                    low = min(low, (price[m], code * 4 + j, m))
                best.append((low[2], low[1]))
            cost = price[best[-1][0]]
            if cost < exact:
                raise ValueError("Reference price error")
            total += 1
            cheap_cost += cost
            true_cost += exact
            if cost > exact:
                worse += 1
                bad += 1
                strict += int(price[1] > price[2])
                tie += int(price[1] == price[2])
                max_gap = max(max_gap, cost - exact)
        hist.append(bad)
        expected = 17 * sum(i * i for i in range(1, 17)) + 17**3 * int(
            order.index(1) < order.index(3)
        )
        if bad != expected:
            raise ValueError("Count does not match exact expression")
    if strict != 24 * 17 * 1496 or tie != 12 * 17**3:
        raise ValueError("Unexpected tie count")
    return dict(
        total=total,
        worse=worse,
        per_order=hist,
        strict=strict,
        tie=tie,
        optimal=true_cost,
        reduced=cheap_cost,
        max_gap=max_gap,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--write", action="store_true")
    args = p.parse_args()
    result = evaluate()
    dest = D / "grid.json"
    if args.write:
        with dest.open("x") as f:
            json.dump(result, f, indent=2)
            f.write("\n")
    if result != json.loads(dest.read_bytes()):
        raise ValueError("Changed grid")
    print(result)
