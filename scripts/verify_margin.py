"""Check the scalar upper bounds by exact fractions and an event sweep. No ML imports."""

import gzip
import json
from fractions import Fraction as F
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "benchmark"


@cache
def bracket(t: int, rho: F) -> tuple[F, F] | None:
    # K^2 from the protocol, treating all specified decimals as exact.
    beta, gamma = F(9, 10), F(999, 1000)
    k2 = (
        (F(1, 1000) * (1 - beta) / (1 - beta ** (t + 1))) ** 2
        * (1 - gamma ** (t + 1))
        / (1 - gamma)
    )
    cutoff = F(1, 10**16) / k2
    if rho**2 <= 27 * cutoff:
        # The difference of reciprocal roots is <= rho / (2*(1+p)^(3/2)).
        return None

    def reaches(p: F) -> bool:
        x, y = 1 + p, 1 + p + rho
        d = 1 / x + 1 / y - cutoff / p
        return d >= 0 and d * d * x * y >= 4

    # Half is inside every remaining interval of this design, checked exactly.
    if not reaches(F(1, 2)):
        raise ValueError("Need a different interior point")
    lo, hi = F(0), F(1, 2)
    for _ in range(48):
        mid = (lo + hi) / 2
        if reaches(mid):
            hi = mid
        else:
            lo = mid
    left = lo
    lo, hi = F(1, 2), F(1)
    while reaches(hi):
        hi *= 2
    for _ in range(48):
        mid = (lo + hi) / 2
        if reaches(mid):
            lo = mid
        else:
            hi = mid
    if left <= 0 or reaches(left) or reaches(hi):
        raise ValueError("Endpoints are not outward")
    return left, hi


def check() -> None:
    states = json.loads(gzip.decompress((ROOT / "results/adam-torch-v1.json.gz").read_bytes()))[
        "cases"
    ]
    report = json.loads((ROOT / "results/adam-margin-v1.json").read_bytes())
    levels = [F(1, 10**i) for i in range(5, 0, -1)]
    totals = [0] * 5
    if len(states) != 132:
        raise ValueError("Incomplete states")
    for state, row in zip(states, report["cases"], strict=True):
        for key in ("dataset", "seed", "owner", "shard"):
            if row[key] != state[key]:
                raise ValueError("Wrong condition")
        values = [F(v) for v in state["second"] if v > 0]
        for i, (rho, score) in enumerate(zip(levels, row["levels"], strict=True)):
            bound = bracket(state["steps"], rho)
            best = active = 0
            if bound:
                # Common c^2 (1-gamma)/gamma lies in v times this interval.
                events = [(v * x, j) for v in values for j, x in enumerate(bound)]
                for _, kind in sorted(events):
                    active += 1 if kind == 0 else -1
                    best = max(best, active)
            if float(rho) != score["rho"] or best != score["scalar_upper"]:
                raise ValueError("Scalar certificate failed")
            totals[i] += best
    if totals != [s["scalar_upper"] for s in report["summary"]]:
        raise ValueError("Totals do not match")
    print("Exact outward scalar bounds on stored float64 inputs", totals)


if __name__ == "__main__":
    check()
