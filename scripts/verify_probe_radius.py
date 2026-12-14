"""Independent replay of a deterministic adaptive class-probe policy."""

import argparse
from collections.abc import Callable

History = tuple[tuple[int, int], ...]
Policy = Callable[[History], int]


def radius(
    clean: list[list[int]],
    candidate: list[int],
    policy: Policy,
    budget: int,
    classes: int = 10,
) -> int:
    """Return the minimum substitutions for at most one mismatch with one row, capped at 2.

    Columns and classes are zero-based. The policy must be deterministic and must
    choose a fresh column for each history reached before rejection or the budget.
    """
    if type(classes) is not int or not 2 <= classes <= 10:
        raise ValueError("classes must be an integer in 2..10")
    if not isinstance(candidate, list) or not 1 <= len(candidate) <= 1024:
        raise ValueError("candidate must be a list of width 1..1024")
    width = len(candidate)
    if type(budget) is not int or not 1 <= budget <= min(16, width):
        raise ValueError("budget must be an integer in 1..min(16, width)")
    if not isinstance(clean, list) or not 1 <= len(clean) <= 256:
        raise ValueError("clean must contain 1..256 rows")
    for row in (candidate, *clean):
        if not isinstance(row, list) or len(row) != width:
            raise ValueError("each row must be a list matching the candidate width")
        if any(type(x) is not int or not 0 <= x < classes for x in row):
            raise ValueError("class labels must be integers in 0..classes-1")
    if not callable(policy):
        raise ValueError("policy must be callable")

    def replay(change_at: int = -1, replacement: int = -1) -> tuple[bool, History]:
        history: History = ()
        used: set[int] = set()
        errors = [0] * len(clean)
        for step in range(budget):
            column = policy(history)
            if type(column) is not int or not 0 <= column < width or column in used:
                raise ValueError("policy must return a distinct in-range integer column")
            used.add(column)
            answer = replacement if step == change_at else candidate[column]
            history += ((column, answer),)
            for i, reference in enumerate(clean):
                errors[i] += reference[column] != answer
            if min(errors) >= 2:
                return False, history
        return True, history

    accepted, original = replay()
    if accepted:
        return 0
    # A single edit must occur on the original prefix, at or before rejection.
    # Only the prefix is shared. Replay the policy on the changed reports.
    for step, (_, answer) in enumerate(original):
        for replacement in range(classes):
            if replacement != answer and replay(step, replacement)[0]:
                return 1
    return 2


def _self_test() -> None:
    clean = [[0] * 7]
    candidate = [0, 1, 1, 1, 0, 0, 0]

    def fixed(history: History) -> int:
        return len(history)

    def adaptive(history: History) -> int:
        if history and history[0][1] == 1:
            return len(history) + 3
        return len(history)

    # Reporting 1 on column 0 spends the allowed mismatch but selects 4, 5, 6
    # instead of 1, 2, 3. All three answers on the new branch match.
    frozen = radius(clean, candidate, fixed, 4, 2)
    changed = radius(clean, candidate, adaptive, 4, 2)
    honest = radius(clean, candidate, adaptive, 2, 2)
    if (frozen, changed, honest) != (2, 1, 0):
        raise AssertionError((frozen, changed, honest))
    print("PASS  first report 0 -> 1 redirects column 1 -> 4  fixed=2  adaptive=1  budget2=0")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true", required=True)
    parser.parse_args()
    _self_test()
