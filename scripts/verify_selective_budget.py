"""Exhaustive minimax check for independent hidden binary modes on up to four cases."""

import argparse
from collections.abc import Sequence
from itertools import product
from typing import Any

Cases = Sequence[Sequence[bool]]
Worlds = tuple[tuple[int, ...], ...]


def _decisions(cases: Cases, worlds: Worlds) -> tuple[bool | None, ...]:
    """Signal only on unanimous True. A mixed vote is still ambiguous."""
    decisions: list[bool | None] = []
    for i, pair in enumerate(cases):
        outcomes = {pair[world[i]] for world in worlds}
        decisions.append(next(iter(outcomes)) if len(outcomes) == 1 else None)
    return tuple(decisions)


def optimum(cases: Cases, budget: int) -> int:
    """Minimize the worst remaining ambiguity after exactly budget distinct queries."""
    if type(budget) is not int:
        raise TypeError("budget must be an integer")
    if not isinstance(cases, Sequence):
        raise TypeError("cases must be an ordered sequence")
    n = len(cases)
    if not 1 <= n <= 4 or not 0 <= budget <= n:
        raise ValueError("require 1 <= n <= 4 and 0 <= budget <= n")
    for pair in cases:
        if not isinstance(pair, Sequence) or len(pair) != 2:
            raise ValueError("each case must contain two decisions")
        if any(type(value) is not bool for value in pair):
            raise TypeError("decisions must be booleans")

    def search(worlds: Worlds, unasked: tuple[int, ...], left: int) -> int:
        if left == 0:
            return _decisions(cases, worlds).count(None)

        costs = []
        for i in unasked:
            rest = tuple(j for j in unasked if j != i)
            # Each branch chooses its own next query after learning this answer.
            branches = []
            for answer in (0, 1):
                consistent = tuple(world for world in worlds if world[i] == answer)
                branches.append(search(consistent, rest, left - 1))
            costs.append(max(branches))
        return min(costs)

    return search(tuple(product((0, 1), repeat=n)), tuple(range(n)), budget)


def _self_test() -> None:
    pairs = tuple(product((False, True), repeat=2))
    worlds = tuple(product((0, 1), repeat=4))
    if _decisions(pairs, worlds) != (False, None, None, True):
        raise AssertionError("incorrect decisions without queries")
    for world in worlds:
        expected = (False, bool(world[1]), not world[2], True)
        if _decisions(pairs, (world,)) != expected:
            raise AssertionError(("incorrect resolved decisions", world))

    arrays = checks = 0
    for n in range(1, 5):
        for cases in product(pairs, repeat=n):
            arrays += 1
            disagreements = sum(a != b for a, b in cases)
            for budget in range(n + 1):
                actual = optimum(cases, budget)
                predicted = max(0, disagreements - budget)
                if actual != predicted:
                    raise AssertionError((cases, budget, actual, predicted))
                checks += 1

    invalid: tuple[tuple[Any, Any, type[Exception]], ...] = (
        (None, 0, TypeError),
        ((), 0, ValueError),
        (pairs + pairs[:1], 0, ValueError),
        (pairs, -1, ValueError),
        (pairs, 5, ValueError),
        (pairs, True, TypeError),
        (pairs, 1.0, TypeError),
        (((False,),), 0, ValueError),
        (((True, False, True),), 0, ValueError),
        (((0, True),), 0, TypeError),
    )
    for bad_cases, bad_budget, error in invalid:
        try:
            optimum(bad_cases, bad_budget)
        except error:
            continue
        raise AssertionError(("accepted invalid input", bad_cases, bad_budget))

    print(f"PASS arrays={arrays} budget_checks={checks} invalid_inputs={len(invalid)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--self-test", action="store_true", required=True)
    parser.parse_args()
    _self_test()
