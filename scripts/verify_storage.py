"""Check checkpoint optima with Z3. Only the candidate plan is supplied by EraSeMap.

Boolean variables for each server and time allow *all* placements, including
unreplicated and mixed ones. No capacity bound or DP recurrence enters the SMT.
"""

import itertools
import json
import random
import subprocess
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "benchmark/random77/placement.json"


def cases():
    rng = random.Random(6771052)
    for limits in ([1, 1], [1, 3, 1], [2, 1, 0], [1, 2, 3, 1], [0, 2, 2, 2], [4, 3, 2, 2]):
        for f in range(len(limits) + 1):
            for n in [4, 6]:
                hist = [rng.randrange(0, 11) for _ in range(n)]
                hist[-1] += 1
                yield hist, limits, f


def direct(hist, layout, f):
    # Exhaust all simultaneous failures separately for each request time.
    masks = list(itertools.combinations(range(len(layout)), f))

    def latest(t, missing):
        return max([0] + [x for i, s in enumerate(layout) if i not in missing for x in s if x <= t])

    return sum(w * min(latest(t, m) for m in masks) for t, w in enumerate(hist))


def formula(hist, slots, f, saved):
    """Score counts every unit of progress protected by f+1 distinct servers."""
    n = len(hist)
    lines = ["(set-logic QF_LIA)"]
    for i, c in enumerate(slots):
        cells = [f"b{i}_{p}" for p in range(1, n)]
        lines.extend(f"(declare-fun {x} () Bool)" for x in cells)
        terms = " ".join(f"(ite {x} 1 0)" for x in cells)
        lines.append(f"(assert (<= (+ {terms}) {c}))")
    gains = []
    for t, w in enumerate(hist):
        if not w:
            continue
        for lo in range(1, t + 1):
            present = []
            for i in range(len(slots)):
                bits = " ".join(f"b{i}_{p}" for p in range(lo, t + 1))
                present.append(f"(ite (or false {bits}) 1 0)")
            gains.append(f"(ite (> (+ {' '.join(present)}) {f}) {w} 0)")
    lines.append(f"(define-fun score () Int (+ 0 {' '.join(gains)}))")
    for op in ["=", ">"]:
        lines.extend(["(push 1)", f"(assert ({op} score {saved}))", "(check-sat)", "(pop 1)"])
    return "\n".join(lines)


def verify(row):
    h, b, f = row["histogram"], row["slots"], row["failures"]
    layout = row["servers"]
    if len(layout) != len(b) or any(
        len(s) > lim
        or len(set(s)) != len(s)
        or any(type(x) is not int or not 1 <= x < len(h) for x in s)
        for s, lim in zip(layout, b, strict=True)
    ):
        raise ValueError("Invalid placement")
    value = direct(h, layout, f)
    if value != row["saved"]:
        raise ValueError("Wrong worst-case saving")
    p = subprocess.run(
        ["z3", "-in"],
        input=formula(h, b, f, value),
        text=True,
        capture_output=True,
        timeout=20,
        check=True,
    )
    if p.stdout.split() != ["sat", "unsat"]:
        raise ValueError((row, p.stdout))


def main():
    rows = json.loads(OUT.read_bytes())
    for row, inputs in zip(rows, cases(), strict=True):
        if (row["histogram"], row["slots"], row["failures"]) != inputs:
            raise ValueError("Changed test case")
        verify(row)
    print(f"Z3: {len(rows)} feasible optima, no strictly better placement exists in these cases.")


if __name__ == "__main__":
    main()
