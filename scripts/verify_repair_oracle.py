"""Independent list-decoding oracle for tiny prime-field checkpoints."""

import argparse
from collections.abc import Iterator
from itertools import combinations, product


def _solutions(rows: list[list[int]], prime: int) -> Iterator[tuple[int, ...]]:
    """Reduce an augmented matrix and enumerate every assignment of free variables."""
    width = len(rows[0]) - 1
    pivots: list[int] = []
    for col in range(width):
        rank = len(pivots)
        pivot = next((i for i in range(rank, len(rows)) if rows[i][col]), None)
        if pivot is None:
            continue
        rows[rank], rows[pivot] = rows[pivot], rows[rank]
        inverse = pow(rows[rank][col], -1, prime)
        basis = [v * inverse % prime for v in rows[rank]]
        rows[rank] = basis
        for i, row in enumerate(rows):
            if i != rank and row[col]:
                rows[i] = [(v - row[col] * b) % prime for v, b in zip(row, basis, strict=True)]
        pivots.append(col)

    if any(row[-1] for row in rows[len(pivots) :]):
        return
    # Distinct positions may have identical columns when n exceeds the prime.
    free = [i for i in range(width) if i not in pivots]
    for values in product(range(prime), repeat=len(free)):
        solution = [0] * width
        for i, value in zip(free, values, strict=True):
            solution[i] = value
        for i, col in enumerate(pivots):
            row = rows[i]
            solution[col] = (row[-1] - sum(row[k] * solution[k] for k in free)) % prime
        yield tuple(solution)


def _supports(n: int, t: int) -> Iterator[tuple[int, ...]]:
    # Zero corrections are allowed, so maximal windows cover all shorter windows.
    width = min(n, 2 * t)
    for start in range(n - width + 1):
        yield tuple(range(start, start + width))
    # Every remaining sparse support extends to t positions outside any single window.
    for positions in combinations(range(n), t):
        if positions[-1] - positions[0] >= width:
            yield positions


def candidates(
    received: tuple[int, ...], expected: tuple[int, ...], prime: int, t: int
) -> set[tuple[int, ...]]:
    """Return all repairs within t substitutions or a 2*t window, using residues 0..p-1."""
    n = len(received)
    if not (n <= 9 and 2 <= prime <= 257 and 1 <= t <= 3 and len(expected) == 2 * t):
        raise ValueError("requires n <= 9, prime <= 257, 1 <= t <= 3 and 2*t sums")
    if any(prime % d == 0 for d in range(2, prime)):
        raise ValueError("modulus must be prime")
    if any(not 0 <= word < prime for word in received):
        raise ValueError("received words must be field residues")

    powers = [[pow(i + 1, j, prime) for i in range(n)] for j in range(2 * t)]
    residual = [
        (target - sum(row[i] * received[i] for i in range(n))) % prime
        for row, target in zip(powers, expected, strict=True)
    ]
    result = set()
    for positions in _supports(n, t):
        matrix = [[row[i] for i in positions] + [residual[j]] for j, row in enumerate(powers)]
        for delta in _solutions(matrix, prime):
            repaired = list(received)
            for i, change in zip(positions, delta, strict=True):
                repaired[i] = (received[i] + change) % prime
            result.add(tuple(repaired))
    return result


def _exhaustive(n: int, prime: int, t: int) -> int:
    """Enumerate original words directly, including checks for unattainable sums."""
    words = list(product(range(prime), repeat=n))
    sums = {
        word: tuple(
            sum(value * i**j for i, value in enumerate(word, 1)) % prime for j in range(2 * t)
        )
        for word in words
    }
    checks = 0
    for received in words:
        by_sum: dict[tuple[int, ...], set[tuple[int, ...]]] = {}
        for original, key in sums.items():
            changed = [i for i in range(n) if original[i] != received[i]]
            if len(changed) <= t or changed[-1] - changed[0] + 1 <= 2 * t:
                by_sum.setdefault(key, set()).add(original)
        for expected in product(range(prime), repeat=2 * t):
            actual = candidates(received, expected, prime, t)
            wanted = by_sum.get(expected, set())
            if actual != wanted:
                raise AssertionError((received, expected, prime, t, actual, wanted))
            checks += 1
    return checks


def _self_test() -> None:
    cases = [(4, 5, 1), (3, 3, 2), (5, 2, 2), (7, 2, 3)]
    checks = sum(_exhaustive(*case) for case in cases)
    collision = candidates((0, 0, 0, 0), (1, 1), 5, 1)
    if collision != {(1, 0, 0, 0), (0, 2, 4, 0), (0, 0, 3, 3)}:
        raise AssertionError(("collision", collision))
    print(f"PASS exhaustive comparisons={checks} (n, prime, t)={cases}")
    print(f"Same sums (1, 1) for {sorted(collision)}. An independent digest can disambiguate.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true", required=True)
    parser.parse_args()
    _self_test()
