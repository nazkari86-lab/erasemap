"""Exhaustive adaptive testing of disjoint triples with one possible flipped answer."""

import argparse
from functools import cache
from itertools import combinations


def optimum(n: int, budget: int) -> int:
    """Maximize the number of faults guaranteed to be rejected by one safe tree."""
    if type(n) is not int or type(budget) is not int:
        raise TypeError("n and budget must be integers")
    if not 1 <= n <= 4 or not 0 <= budget <= 3 * n:
        raise ValueError("require 1 <= n <= 4 and 0 <= budget <= 3*n")

    # Bits 0..n-1 denote faults. Only the selected targets and clean constrain a tree.
    clean = 1 << n

    @cache
    def feasible(left: tuple[int, ...], fresh: int, spent: int, steps: int) -> bool:
        # Fresh hypotheses match every answer; spent ones have exactly one mismatch.
        possible = fresh | spent
        if (possible & clean) == 0 or possible == clean:
            return True  # Safe to reject, or safe to accept, respectively.
        if steps == 0:
            return False

        for group, count in enumerate(left):
            if count == 0:
                continue
            # Unused coordinates in one group agree under every hypothesis.
            rest = (*left[:group], count - 1, *left[group + 1 :])
            one = 1 << group
            for matches in (~one, one):  # Observed 0 and 1 under the same query.
                next_fresh = fresh & matches
                next_spent = (spent & matches) | (fresh & ~matches)
                if not feasible(rest, next_fresh, next_spent, steps - 1):
                    break
            else:
                return True
        return False

    for size in range(n, 0, -1):
        for targets in combinations(range(n), size):
            mask = sum(1 << i for i in targets)
            if feasible((3,) * n, clean | mask, 0, budget):
                return size
    return 0


def _coordinate_check(n: int, budget: int) -> int:
    """Enumerate coordinate trees that reject as soon as clean is impossible."""
    faults = tuple(0b111 << (3 * i) for i in range(n))

    @cache
    def guarantees(asked: int, ones: int) -> set[int]:
        if ones.bit_count() > 1:
            return {(1 << n) - 1}  # Clean is impossible, so reject immediately.
        if asked.bit_count() == budget:
            # Forced acceptance. A fault is ruled out only after two mismatches.
            return {
                sum(
                    1 << i
                    for i, fault in enumerate(faults)
                    if ((fault & asked) ^ ones).bit_count() > 1
                )
            }

        # Any early acceptance can be extended to the budget without losing guarantees.
        results: set[int] = set()
        for j in range(3 * n):
            bit = 1 << j
            if asked & bit:
                continue
            zero = guarantees(asked | bit, ones)
            one = guarantees(asked | bit, ones | bit)
            results.update(a & b for a in zero for b in one)
        return results

    best = max(mask.bit_count() for mask in guarantees(0, 0))
    guarantees.cache_clear()
    return best


def _self_test() -> None:
    for n in range(1, 5):
        row = []
        for budget in range(3 * n + 1):
            result = optimum(n, budget)
            reference = _coordinate_check(n, budget)
            if result != reference:
                raise AssertionError((n, budget, result, reference))
            row.append(result)
        print(f"n={n}: {row}")

    for n, budget in ((0, 0), (5, 0), (1, -1), (2, 7)):
        try:
            optimum(n, budget)
        except ValueError:
            continue
        raise AssertionError(f"accepted invalid bounds {n=}, {budget=}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true", required=True)
    parser.parse_args()
    _self_test()
