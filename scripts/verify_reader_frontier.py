"""Exhaustive rational-span oracle for one restricted recovery worker.

An observation matrix A has one indicator row per opened pair or raw block.
A quantity is recoverable exactly when its coefficient vector is in row(A),
equivalently when it annihilates every vector in ker(A) over the rationals.
We track a basis of invisible changes to the survivor values. Dropped owners
have fixed zero coordinates throughout. No archive or project code is needed.
"""

import argparse

Vector = tuple[int, ...]
Basis = tuple[Vector, ...]
Point = tuple[int, int, int]


def _restrict(basis: Basis, owners: Vector) -> Basis | None:
    """Intersect the kernel with one observation's kernel. None means redundant."""
    weights = [sum(v[i] for i in owners) for v in basis]
    pivot = next((k for k, weight in enumerate(weights) if weight), None)
    if pivot is None:
        return None

    # Eliminate the pivot without division. Each remaining direction is
    # rescaled by a nonzero integer or left unchanged, preserving a Q-basis.
    scale, direction = weights[pivot], basis[pivot]
    result = []
    for k, v in enumerate(basis):
        if k == pivot:
            continue
        weight = weights[k]
        if weight:
            v = tuple(scale * a - weight * b for a, b in zip(v, direction, strict=True))
        result.append(v)
    return tuple(result)


def frontier(
    order: Vector, counts: Vector, drop: Vector, lost: Vector = (), blocked: Vector = ()
) -> tuple[Point, ...]:
    """Return sorted nondominated (exposed owners, raw rows, pair files) triples.

    Slot k joins order[k] to its cyclic successor. lost indexes slots, while
    drop, blocked and counts use owner IDs. A raw block costs counts[i] rows.
    """
    n = len(order)
    survivors = tuple(i for i in range(n) if i not in drop)
    initial = tuple(tuple(int(i == j) for j in range(n)) for i in survivors)
    reads: list[tuple[Vector, int, int]] = []
    for slot, i in enumerate(order):
        j = order[(slot + 1) % n]
        if slot not in lost and i in survivors and j in survivors:
            reads.append(((i, j), 0, 1))
    for i in survivors:
        if i not in blocked:
            reads.append(((i,), counts[i], 0))

    candidates: set[Point] = set()

    def search(start: int, basis: Basis, cost: int, files: int) -> None:
        # The total is fixed iff every invisible change sums to zero.
        if all(sum(v) == 0 for v in basis):
            exposed = sum(all(v[i] == 0 for v in basis) for i in survivors)
            candidates.add((exposed, cost, files))
            # More reads can only increase cost or files and never hide a unit.
            return
        # Increasing indices enumerate subsets once. A redundant read can be
        # deleted from any completion without affecting its span.
        for k in range(start, len(reads)):
            owners, rows, pairs = reads[k]
            restricted = _restrict(basis, owners)
            if restricted is not None:
                search(k + 1, restricted, cost + rows, files + pairs)

    search(0, initial, 0, 0)
    result: list[Point] = []
    for point in sorted(candidates):
        # Previous points already have no greater exposure. Later distinct
        # points cannot dominate this one in lexicographic order.
        if not any(cost <= point[1] and files <= point[2] for _, cost, files in result):
            result.append(point)
    return tuple(result)


def _self_test() -> None:
    example = ((0, 1, 2, 3), (3, 1, 3, 5), (3,))
    assert frontier(*example) == ((1, 3, 1), (3, 1, 2), (3, 7, 0))
    assert frontier(*example, blocked=(0, 2)) == ((3, 1, 2),)
    assert frontier(*example, blocked=(0, 1, 2)) == ()

    # The only surviving pair crosses the end of the order.
    wrap = ((2, 0, 1), (9, 4, 2), (0,))
    assert frontier(*wrap, blocked=(1, 2)) == ((0, 0, 1),)
    assert frontier(*wrap, lost=(2,), blocked=(1,)) == ()
    assert frontier(*wrap, lost=(2,)) == ((2, 6, 0),)

    # Slot 2 joins owners 4 and 1. Owner 3 must be read separately.
    split = ((3, 0, 4, 1, 2), (5, 2, 9, 7, 3), (0, 2))
    assert frontier(*split) == ((1, 7, 1), (3, 12, 0))
    assert frontier(*split, blocked=(3,)) == ()
    assert frontier(*split, lost=(2,)) == ((3, 12, 0),)

    assert frontier(tuple(range(9)), (1,) * 9, (8,)) == (
        (0, 0, 4), (2, 2, 3), (4, 4, 2), (6, 6, 1), (8, 8, 0)
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true", help="check known frontiers")
    if parser.parse_args().self_test:
        _self_test()
        print("Reader frontier self-test passed.")
    else:
        parser.print_help()
