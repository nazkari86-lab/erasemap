"""Internal finite-domain census. Full Cartesian products, including ties and no-ops."""

import argparse
import json
from itertools import product
from pathlib import Path

from erasemap.publication import schedule
from scripts.verify_plan import SOURCE, fingerprint, oracle

DOMAINS = ((2, 2, 3), (3, 1, 3), (3, 2, 2), (4, 1, 2))
OUTPUT = Path("benchmark/results/exhaustive.json")


def census(n, queries, levels):
    tally = dict(cases=0, eligible=0, excluded=0, vulnerable=0, states=0, joint_cases=0)
    for raw in product(range(levels), repeat=2 * queries * n):
        a = [list(raw[i : i + n]) for i in range(0, len(raw), n)]
        for k in range(1, n):
            case = dict(old=a[:queries], clean=a[queries:], k=k)
            answer = oracle(case, schedule(**case))
            tally["cases"] += 1
            tally["excluded"] += queries - answer["eligible"]
            tally["joint_cases"] += answer["required"] > 1
            for key in ("states", "eligible", "vulnerable"):
                tally[key] += answer[key]
    if tally["cases"] != (n - 1) * levels ** (2 * queries * n):
        raise ValueError("Incomplete enumeration")
    return dict(items=n, queries=queries, levels=levels, counts=tally)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--check", action="store_true")
    args = cli.parse_args()
    domains = [census(*d) for d in DOMAINS]
    totals = {k: sum(d["counts"][k] for d in domains) for k in domains[0]["counts"]}
    value = dict(scheduler=fingerprint(SOURCE.read_bytes()), domains=domains, totals=totals)
    if args.check:
        if json.loads(OUTPUT.read_text()) != value:
            raise SystemExit("Census changed")
    else:
        with OUTPUT.open("x") as out:
            json.dump(value, out, indent=2)
            out.write("\n")
    print(totals)
