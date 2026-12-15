"""Clean-room generator and checker for small ordered-update instances."""

from __future__ import annotations

import random
import re
import shutil
import subprocess
from typing import Any


def generate(seed: str) -> list[dict[str, Any]]:
    """Return 180 deterministic, varied small instances from a hexadecimal seed."""
    if not isinstance(seed, str) or re.fullmatch(r"[0-9a-fA-F]+", seed) is None:
        raise ValueError("seed must be a non-empty hexadecimal string")
    rng = random.Random(int(seed, 16))
    cases: list[dict[str, Any]] = []

    for index in range(180):
        ncols = 2 + rng.randrange(5)
        nrows = 1 + rng.randrange(6)
        mode = index % 6
        if mode == 2:
            ncols = max(3, ncols)
            nrows = max(3, nrows)

        old = [[rng.randrange(5) for _ in range(ncols)] for _ in range(nrows)]
        clean = [[rng.randrange(5) for _ in range(ncols)] for _ in range(nrows)]

        if mode == 1:  # Dense ties, with several distinct score levels.
            old = [[rng.randrange(2) for _ in range(ncols)] for _ in range(nrows)]
            clean = [[rng.randrange(2) for _ in range(ncols)] for _ in range(nrows)]
        elif mode == 2:  # Three rows whose preferences rotate across three columns.
            for row in range(3):
                old[row][:3] = [3, 2, 1][row:] + [3, 2, 1][:row]
                clean[row][:3] = [2, 1, 3][row:] + [2, 1, 3][:row]
        elif mode == 3:  # Deliberate endpoint top-k changes.
            for row in range(nrows):
                old[row][0], old[row][-1] = 8, 0
                clean[row][0], clean[row][-1] = 0, 8
        elif mode == 4:  # Include unchanged columns and query controls.
            if ncols > 2:
                for row in range(nrows):
                    clean[row][1] = old[row][1]
            if nrows > 1:
                clean[-1] = old[-1][:]

        # Ensure there is at least one required switch while retaining no-op
        # rows/columns in the control cases above.
        if all(old[row][col] == clean[row][col]
               for row in range(nrows) for col in range(ncols)):
            clean[0][0] = old[0][0] + 1

        changed = [col for col in range(ncols)
                   if any(old[row][col] != clean[row][col] for row in range(nrows))]
        k = 1 + rng.randrange(ncols)
        costs = [1 + rng.randrange(20) for _ in range(nrows)]
        capacity = 1 + rng.randrange(len(changed))
        cases.append({
            "old": old,
            "clean": clean,
            "costs": costs,
            "k": k,
            "capacity": capacity,
        })
    return cases


def _integer(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _case_shape(case: Any) -> tuple[list[list[int]], list[list[int]], list[int], int, int, list[int]]:
    if not isinstance(case, dict):
        raise ValueError("case must be an object")
    old, clean, costs = case.get("old"), case.get("clean"), case.get("costs")
    k, capacity = case.get("k"), case.get("capacity")
    if not isinstance(old, list) or not old or not isinstance(clean, list) or len(old) != len(clean):
        raise ValueError("old and clean must be non-empty matrices with equal row counts")
    if any(not isinstance(row, list) for row in old + clean):
        raise ValueError("matrix rows must be lists")
    ncols = len(old[0])
    if ncols < 1 or any(len(row) != ncols for row in old + clean):
        raise ValueError("matrices must be rectangular and have equal dimensions")
    if any(not _integer(x) for row in old + clean for x in row):
        raise ValueError("matrix scores must be integers")
    if not isinstance(costs, list) or len(costs) != len(old) or any(
        not _integer(cost) or cost <= 0 for cost in costs
    ):
        raise ValueError("costs must be positive integers, one per row")
    if not _integer(k) or not 1 <= k <= ncols:
        raise ValueError("k must be an integer in [1, number of columns]")
    if not _integer(capacity) or capacity < 1:
        raise ValueError("capacity must be a positive integer")
    changed = [col for col in range(ncols)
               if any(old[row][col] != clean[row][col] for row in range(len(old)))]
    return old, clean, costs, k, capacity, changed


def _top_k(scores: list[int], k: int) -> frozenset[int]:
    return frozenset(sorted(range(len(scores)), key=lambda col: (-scores[col], col))[:k])


def _sum(expressions: list[str]) -> str:
    if not expressions:
        return "0"
    return expressions[0] if len(expressions) == 1 else f"(+ {' '.join(expressions)})"


def _smt_problem(old: list[list[int]], clean: list[list[int]], costs: list[int],
                 k: int, capacity: int, changed: list[int], bound: int) -> str:
    rows, cols, count = len(old), len(old[0]), len(changed)
    lines = ["(set-logic QF_LIA)", "(set-option :produce-models false)", "(set-option :timeout 1000)"]
    for pos in range(count):
        lines.append(f"(declare-const p{pos} Int)")
    for row in range(rows):
        lines.append(f"(declare-const d{row} Bool)")
    for pos in range(count):
        lines.append(f"(declare-const b{pos} Bool)")
    for pos in range(count):
        lines.append(f"(assert (and (<= 0 p{pos}) (< p{pos} {count})))")
    if count > 1:
        lines.append("(assert (distinct " + " ".join(f"p{i}" for i in range(count)) + "))")
    if count:
        lines.append(f"(assert b{count - 1})")  # The final endpoint is always checked.
        for end in range(count):
            prior = [f"b{pos}" for pos in range(max(0, end - capacity), end)]
            if end + 1 <= capacity:
                prior.append("true")  # Virtual boundary immediately before the first group.
            lines.append(f"(assert (=> b{end} (or {' '.join(prior)})))")

    for row in range(rows):
        initial = _top_k(old[row], k)
        for end in range(count):
            switched = {
                col: "(or " + " ".join(
                    f"(= p{pos} {changed.index(col)})" for pos in range(end + 1)
                ) + ")"
                if col in changed else "false"
                for col in range(cols)
            }
            current_score = {
                col: f"(ite {switched[col]} {clean[row][col]} {old[row][col]})"
                for col in range(cols)
            }
            for col in range(cols):
                better = []
                for other in range(cols):
                    if other == col:
                        continue
                    better.append(
                        f"(ite (or (> {current_score[other]} {current_score[col]}) "
                        f"(and (= {current_score[other]} {current_score[col]}) (< {other} {col}))) 1 0)"
                    )
                member = f"(< {_sum(better)} {k})"
                expected = "true" if col in initial else "false"
                lines.append(
                    f"(assert (=> (and (not d{row}) b{end}) (= {member} {expected})))"
                )
    total = _sum([f"(ite d{row} {costs[row]} 0)" for row in range(rows)])
    lines.extend([f"(assert (< {total} {bound}))", "(check-sat)", "(exit)"])
    return "\n".join(lines) + "\n"


def verify(case: dict, plan: dict) -> None:
    """Validate a plan and reject it unless Z3 proves no lower diversion cost exists."""
    old, clean, costs, k, capacity, changed = _case_shape(case)
    if not isinstance(plan, dict) or plan.get("status") != "OPTIMAL":
        raise ValueError('plan status must be "OPTIMAL"')
    cost = plan.get("cost")
    if not _integer(cost) or cost < 0:
        raise ValueError("plan cost must be a non-negative integer")
    direct, divert, groups = plan.get("direct"), plan.get("divert"), plan.get("groups")
    rows = len(old)
    for name, members in (("direct", direct), ("divert", divert)):
        if not isinstance(members, list) or any(not _integer(x) for x in members):
            raise ValueError(f"{name} must be a list of integer row indices")
        if len(set(members)) != len(members) or any(x < 0 or x >= rows for x in members):
            raise ValueError(f"{name} contains duplicate or out-of-range row indices")
    if set(direct).intersection(divert) or set(direct).union(divert) != set(range(rows)):
        raise ValueError("direct and divert must partition all rows")
    if cost != sum(costs[row] for row in divert):
        raise ValueError("plan cost does not equal the diverted-row costs")
    if not isinstance(groups, list):
        raise ValueError("groups must be a list of column lists")
    flattened: list[int] = []
    for group in groups:
        if not isinstance(group, list) or not group:
            raise ValueError("every group must be a non-empty list")
        if len(group) > capacity:
            raise ValueError("a group exceeds capacity")
        if any(not _integer(col) for col in group):
            raise ValueError("column indices must be integers")
        flattened.extend(group)
    if len(flattened) != len(set(flattened)) or set(flattened) != set(changed):
        raise ValueError("groups must partition exactly the changed columns")

    switched: set[int] = set()
    for group in groups:
        switched.update(group)
        for row in direct:
            visible = [clean[row][col] if col in switched else old[row][col]
                       for col in range(len(old[row]))]
            if _top_k(visible, k) != _top_k(old[row], k):
                raise ValueError("a direct row changes its top-k set at a group boundary")

    z3 = shutil.which("z3")
    if z3 is None:
        raise RuntimeError("standalone z3 CLI is required to prove optimality")
    problem = _smt_problem(old, clean, costs, k, capacity, changed, cost)
    try:
        result = subprocess.run(
            [z3, "-in", "-smt2"], input=problem, text=True, capture_output=True,
            timeout=2, check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("z3 timed out; optimality was not established") from exc
    if result.returncode != 0:
        raise RuntimeError(f"z3 failed with exit status {result.returncode}")
    answer = result.stdout.strip().splitlines()
    if answer != ["unsat"]:
        detail = answer[0] if answer else result.stderr.strip() or "no solver result"
        raise ValueError(f"z3 did not prove optimality (result: {detail})")
