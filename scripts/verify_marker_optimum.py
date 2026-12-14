"""Independent exhaustive audit of a trusted one-bit continuation marker."""

import argparse
from itertools import product


def optimum(n: int, conflicts: list[tuple[int, tuple[int, ...]]]) -> dict:
    """Count optimal assignments with bit zero fixed to 0 and return the first."""
    if type(n) is not int or not 1 <= n <= 16:
        raise ValueError("n must be an integer in 1..16")
    if not isinstance(conflicts, list):
        raise ValueError("conflicts must be a list")
    for row in conflicts:
        if not isinstance(row, tuple) or len(row) != 2:
            raise ValueError("each conflict must be a pair")
        i, legal_ids = row
        if not isinstance(legal_ids, tuple):
            raise ValueError("legal_ids must be a tuple")
        for index in (i, *legal_ids):
            if type(index) is not int or not 0 <= index < n:
                raise ValueError("continuation indices must be integers in range(n)")

    best = -1
    first = []
    ties = 0
    for suffix in product((0, 1), repeat=n - 1):
        bits = (0, *suffix)
        score = sum(all(bits[j] != bits[i] for j in ids) for i, ids in conflicts)
        if score > best:
            best = score
            first = list(bits)
            ties = 1
        elif score == best:
            ties += 1
    return {"score": best, "bits": first, "ties": ties}


def _self_test() -> None:
    def check(rows, score, bits, ties):
        actual = optimum(len(bits), rows)
        expected = {"score": score, "bits": bits, "ties": ties}
        if actual != expected:
            raise AssertionError((actual, expected))

    check([], 0, [0], 1)
    check([(0, ()), (0, (0,))], 1, [0], 1)
    check([(0, (1, 0))], 0, [0, 0], 2)
    check([(0, (1, 1, 2)), (1, (2,))], 1, [0, 0, 1], 3)

    triangle = [(0, (1,)), (1, (2,)), (2, (0,))]
    check(triangle, 2, [0, 0, 1], 3)
    check([*triangle, triangle[0]], 3, [0, 1, 0], 2)

    # An even cycle can block every edge only by alternating the bits.
    check([(i, ((i + 1) % 16,)) for i in range(16)], 16, [0, 1] * 8, 1)
    check([], 0, [0] * 16, 32768)

    invalid = [
        (True, []), (1.0, []), (0, []), (17, []),
        (2, None), (2, ()), (2, [None]), (2, [[0, ()]]),
        (2, [(0,)]), (2, [(0, (), 1)]), (2, [(0, [])]),
    ]
    for bad in (True, False, -1, 2, 1.0, "0", None):
        invalid.extend([(2, [(bad, ())]), (2, [(0, (0, bad))])])
    for n, rows in invalid:
        try:
            optimum(n, rows)
        except ValueError:
            continue
        raise AssertionError(f"accepted invalid input {n!r}, {rows!r}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true", required=True)
    parser.parse_args()
    _self_test()
    print("Marker optimum self-test passed")
