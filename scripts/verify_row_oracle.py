"""Exhaustive checkpoint replay oracle for tiny row schedules."""

import argparse
from collections.abc import Iterator
from itertools import combinations, product
from typing import TypeVar


def minimum(
    events: tuple[tuple[int, ...], ...],
    removed: frozenset[int],
    cached: frozenset[tuple[int, int]],
) -> int:
    """Return the fewest retained events needed to obtain every retrained final row."""
    # Initial versions are negative. Both histories share one table of expression IDs.
    original = {r: -1 - r for rows in events for r in rows}
    retrained = original.copy()
    free = set(original.values())
    expressions: dict[tuple[int, int, tuple[int, ...]], int] = {}

    def advance(state: dict[int, int], i: int) -> tuple[frozenset[int], frozenset[int]]:
        rows = events[i]
        inputs = tuple(state[r] for r in rows)
        for r in rows:
            state[r] = expressions.setdefault((i, r, inputs), len(expressions))
        return frozenset(inputs), frozenset(state[r] for r in rows)

    snapshots: dict[int, set[int]] = {}
    for i, r in cached:
        snapshots.setdefault(i, set()).add(r)

    steps = []
    for i in range(len(events)):
        advance(original, i)
        if i not in removed:
            steps.append(advance(retrained, i))
        for r in snapshots.get(i, ()):
            if r in original and original[r] == retrained[r]:
                free.add(original[r])

    # Versions are immutable. Schedule order respects every producer-consumer edge,
    # so no permutation or repeated execution can improve a feasible subset.
    targets = set(retrained.values())
    for cost in range(len(steps) + 1):
        for plan in combinations(steps, cost):
            available = free.copy()
            for inputs, outputs in plan:
                if not inputs <= available:
                    break
                available.update(outputs)
            else:
                if targets <= available:
                    return cost
    raise AssertionError("Replaying every retained event must be feasible")


_T = TypeVar("_T")


def _subsets(items: tuple[_T, ...]) -> Iterator[frozenset[_T]]:
    for size in range(len(items) + 1):
        yield from map(frozenset, combinations(items, size))


def _self_test() -> None:
    joint = ((0,), (1,), (0, 1))
    chain = ((0,), (0, 1), (1, 2), (2,), (9,))
    examples = (
        ((), (), (), 0),
        (((), (7,)), (1,), ((1, 7),), 0),
        (joint, (), (), 3),
        (joint, (), ((2, 0),), 3),
        (joint, (), ((2, 0), (2, 1)), 0),
        (joint, (2,), ((2, 0), (2, 1)), 2),
        (joint, (0,), ((1, 1), (2, 0), (2, 1)), 1),
        (((4,), (4,)), (1,), ((1, 4),), 1),
        (((4,), (4,)), (1,), ((0, 4),), 0),
        (((4,), (8,)), (), ((1, 4),), 1),
        (((4,),), (), ((0, 8),), 1),
        (chain, (0,), ((1, 0), (2, 1), (3, 2), (4, 9)), 3),
        (chain, (1, 2), ((0, 0), (3, 2), (4, 9)), 1),
        (((0, 1), (0,), (1,)), (), ((1, 0), (0, 1)), 1),
    )
    for events, deleted, entries, expected in examples:
        actual = minimum(events, frozenset(deleted), frozenset(entries))
        if actual != expected:
            raise AssertionError((events, deleted, entries, expected, actual))

    cases = 0
    for n in range(4):
        for schedule in product(((0,), (1,), (0, 1)), repeat=n):
            outputs = tuple((i, r) for i, rows in enumerate(schedule) for r in rows)
            for removed in _subsets(tuple(range(n))):
                costs: dict[frozenset[tuple[int, int]], int] = {}
                for cache in _subsets(outputs):
                    cost = minimum(schedule, removed, cache)
                    if not 0 <= cost <= n - len(removed):
                        raise AssertionError(("bounds", schedule, removed, cache, cost))
                    if not cache and cost != n - len(removed):
                        raise AssertionError(("no cache", schedule, removed, cost))
                    if not removed and len(cache) == len(outputs) and cost != 0:
                        raise AssertionError(("full cache", schedule, cost))
                    if any(cost > costs[cache - {entry}] for entry in cache):
                        raise AssertionError(("monotonicity", schedule, removed, cache))
                    costs[cache] = cost
                    cases += 1
    print(f"OK: {len(examples)} hand examples, {cases} exhaustive cases (bounds, monotonicity)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true", required=True)
    parser.parse_args()
    _self_test()
