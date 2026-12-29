"""Two solver models of the file placement problem. No EraSeMap imports."""

import argparse
import hashlib
import json
from itertools import combinations
from pathlib import Path

from scripts.prove_prices import cvc, solve
from scripts.verify_storage import direct, formula

BASE = Path(__file__).resolve().parents[1] / "benchmark/quotas"


def explicit(hist, limits, failures, claim):
    """Choose files and a guaranteed payoff independently for each request.

    For *each* set of lost servers the payoff must be <= the latest eligible
    time on a surviving server. This is a lower-bound witness on the actual
    payoff. The actual payoff of the submitted plan is checked separately.
    """
    lines = ["(set-logic QF_LIA)"]
    n = len(hist)
    hosts = set(range(len(limits)))
    for j, bound in enumerate(limits):
        names = [f"keep_{j}_{i}" for i in range(1, n)]
        lines.extend(f"(declare-const {v} Bool)" for v in names)
        count = " ".join(f"(ite {v} 1 0)" for v in names)
        lines.append(f"(assert (<= (+ {count}) {bound}))")
    terms = []
    for t in range(1, n):
        if not hist[t]:
            continue
        lines.extend(
            [f"(declare-const pay{t} Int)", f"(assert (and (<= 0 pay{t}) (<= pay{t} {t})))"]
        )
        terms.append(f"(* {hist[t]} pay{t})")
        for failure in combinations(sorted(hosts), failures):
            alive = sorted(hosts - set(failure))
            for v in range(1, t + 1):
                witness = " ".join(f"keep_{j}_{i}" for i in range(v, t + 1) for j in alive)
                lines.append(f"(assert (or false (< pay{t} {v}) {witness}))")
    lines.append(f"(define-fun total () Int (+ 0 0 {' '.join(terms)}))")
    for relation in ("=", ">"):
        lines += ["(push 1)", f"(assert ({relation} total {claim}))", "(check-sat)", "(pop 1)"]
    return "\n".join(lines) + "\n"


def check(ok, message):
    if not ok:
        raise ValueError(message)


def inputs(row):
    hist, b, f = row["histogram"], row["slots"], row["failures"]
    layout = row["servers"]
    n = len(hist)
    check(
        4 <= n <= 7 and all(type(x) is int and x >= 0 for x in hist) and sum(hist) > 0, "histogram"
    )
    check(len(layout) == len(b) and 0 <= f <= len(b), "shape")
    check(
        all(
            len(set(a)) == len(a) <= limit and all(type(x) is int and 0 < x < n for x in a)
            for a, limit in zip(layout, b, strict=True)
        ),
        "layout",
    )
    value = direct(hist, layout, f)
    check(row["saved"] == value and value + row["replay"] == sum(hist) * n, "reported score")
    points = row["points"]
    check(
        all(
            set(points) == set().union(*(set(layout[j]) for j in ids))
            for ids in combinations(range(len(b)), len(b) - f)
        ),
        "coverage",
    )
    m = len(set(points))
    grid = [i * n // (m + 1) for i in range(m + 1)]
    baseline = sum(w * max(t for t in grid if t <= i) for i, w in enumerate(hist))
    check(value >= baseline, "worse than uniform")
    return hist, b, f, value, baseline


def verify(rows, engine):
    encode, run = (formula, solve) if engine == "z3" else (explicit, cvc)
    control = run(encode([1, 1, 1, 1], [1, 1], 1, 0))
    check(control == ["sat", "sat"], "negative control failed")
    results = []
    for (g, i), row in zip(((g, i) for g in range(6) for i in range(24)), rows, strict=True):
        check((row["group"], row["index"]) == (g, i), "selection")
        h, b, f, score, base = inputs(row)
        answer = run(encode(h, b, f, score))
        check(answer == ["sat", "unsat"], (g, i, answer))
        results.append([g, i, score, base, *answer])
    return results


def main():
    p = argparse.ArgumentParser()
    p.add_argument("engine", choices=["z3", "cvc5"])
    p.add_argument("--pin", required=True)
    parsed = p.parse_args()
    raw = (BASE / "plans.json").read_bytes()
    check(hashlib.sha256(raw).hexdigest() == parsed.pin, "Wrong frozen predictions")
    results = verify(json.loads(raw), parsed.engine)
    print(json.dumps({"plans": parsed.pin, "results": results}, separators=(",", ":")))


if __name__ == "__main__":
    main()
