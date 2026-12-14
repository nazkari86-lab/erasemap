"""Independent exhaustive replay of a deterministic class-only audit."""

import argparse
from collections.abc import Callable

History = tuple[tuple[int, int], ...]


def check(
    clean: list[list[int]],
    candidate: list[int],
    classes: int,
    budget: int,
    choose: Callable[[History], int],
    tolerance: int,
) -> dict[str, object]:
    """Return the exact run's verdict and call count, plus a least-error escape if any."""
    if type(classes) is not int or not 2 <= classes <= 10:
        raise ValueError("classes must be an integer in 2..10")
    if type(budget) is not int or not 1 <= budget <= 16:
        raise ValueError("budget must be an integer in 1..16")
    if type(tolerance) is not int or tolerance not in (0, 1):
        raise ValueError("tolerance must be 0 or 1")
    width = len(candidate)
    for row in [candidate, *clean]:
        if len(row) != width or any(type(y) is not int or not 0 <= y < classes for y in row):
            raise ValueError("expected equal-width rows of valid class labels")

    def replay(position: int = -1, replacement: int = -1) -> tuple[bool, list[int]]:
        history: History = ()
        while any(sum(row[j] != y for j, y in history) <= tolerance for row in clean):
            if len(history) == min(budget, width):
                return False, [y for _, y in history]
            column = choose(history)
            if type(column) is not int or not 0 <= column < width:
                raise ValueError("invalid query column")
            if any(j == column for j, _ in history):
                raise ValueError("repeated query column")
            label = replacement if len(history) == position else candidate[column]
            history += ((column, label),)
        return True, [y for _, y in history]

    detected, exact = replay()
    escape = None if detected else exact
    if tolerance:
        # Before the sole substitution the policy follows the exact run, even at early exits.
        for position, true_label in enumerate(exact):
            for label in range(classes):
                if label == true_label:
                    continue
                rejected, observed = replay(position, label)
                if not rejected and escape is None:
                    escape = observed
    return {
        "detected": detected,
        "guaranteed": escape is None,
        "calls": len(exact),
        "escape": escape,
    }


def _self_test() -> None:
    clean = [[0, 0, 0, 0, 0]]
    candidate = [1, 1, 1, 0, 0]

    def adaptive(history: History) -> int:
        return len(history) + 2 if history and history[0][1] == 2 else len(history)

    # The full unaltered schedule has distance three. The actual audit stops at two.
    nominal: History = ()
    for _ in range(3):
        column = adaptive(nominal)
        nominal += ((column, candidate[column]),)
    assert min(sum(row[j] != y for j, y in nominal) for row in clean) == 3
    assert check(clean, candidate, 3, 3, len, 1) == {
        "detected": True, "guaranteed": True, "calls": 2, "escape": None,
    }
    # Only the third class diverts the policy to columns 3 and 4.
    assert check(clean, candidate, 3, 3, adaptive, 1) == {
        "detected": True, "guaranteed": False, "calls": 2, "escape": [2, 0, 0],
    }
    assert check(clean, candidate, 3, 3, adaptive, 0) == {
        "detected": True, "guaranteed": True, "calls": 1, "escape": None,
    }
    assert check([[0, 0], [9, 9]], [9, 9], 10, 16, len, 1) == {
        "detected": False, "guaranteed": False, "calls": 2, "escape": [9, 9],
    }
    try:
        check([[0, 0]], [0, 0], 2, 2, lambda _: 0, 1)
    except ValueError as exc:
        assert "repeated" in str(exc)
    else:
        raise AssertionError("accepted a repeated query")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true", required=True)
    parser.parse_args()
    _self_test()
    print("Adaptive path self-test passed")
