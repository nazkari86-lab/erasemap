"""Independent path enumeration and a post-hoc check for an incomplete legal menu."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from erasemap.adaptive_labels import Router
from experiments.run_adaptive_labels import NEW
from experiments.run_continuation import BASE, compare, read_json
from experiments.run_labels import read_gzip
from scripts.verify_adaptive_paths import check


def verify(policy, row, budget):
    def choose(history):
        if len(history) < len(policy.prefix):
            return policy.prefix[len(history)]
        answers = [y for _, y in history[: len(policy.prefix)]]
        return policy.route(answers)[len(history)]

    ref = check([list(v) for v in policy.clean], row, policy.classes, budget, choose, policy.t)
    result = policy.run(row.__getitem__, budget)
    first = policy.guarantee(row)
    compare(
        [ref["calls"], ref["detected"], ref["guaranteed"]],
        [result["calls"], result["detected"], 0 < first <= budget],
    )
    return ref


def audit():
    results = read_json(BASE / "results/adaptive-labels-v1.json")
    cases = [r for r in results["cases"] if r["dataset"] == "digits"]
    total = 0
    rows = []
    for r, stored in zip(read_gzip(NEW)["cases"], cases, strict=True):
        clean = r["clean"]
        extra = r["faults"]["two_clean"]
        stale = r["faults"]["both"]
        out = {"seed": r["seed"], "owner": r["owner"]}
        for t, mode, budget in ((0, "exact", 4), (1, "one", 16)):
            prefix = r["orders"]["shadow3" if t else "shadow"][:2]
            plan = Router(clean, r["shadows"], 10, prefix, t)
            for b in (4, 16):
                verify(plan, stale[0], b)
                total += 1
            wide = Router(clean + extra, r["shadows"], 10, prefix, t)
            # In a sensitivity check change only the decision rule. Freeze all
            # possible routes, even ones never seen without a substitution.
            wide.routes = {(i, j): plan.route((i, j)) for i in range(10) for j in range(10)}
            for name, xs in (("both", stale), ("two_clean", extra)):
                before = [plan.guarantee(x) for x in xs]
                compare(stored[mode][name]["route"], before)
                after = [wide.guarantee(x) for x in xs]
                if any(k and (not h or k < h) for h, k in zip(before, after, strict=True)):
                    raise ValueError("Adding legal rows unexpectedly improved detection")
                if name == "two_clean" and any(after):
                    raise ValueError("False alarm inside widened menu")
                out[mode + "_" + name] = [
                    sum(0 < k <= budget for k in vs) for vs in (before, after)
                ]
        rows.append(out)
    if total != 256:
        raise ValueError("Missing enumerations")
    totals = {k: [sum(row[k][j] for row in rows) for j in (0, 1)] for k in rows[0] if "_" in k}
    return dict(checked=total, arms=1024, totals=totals, cases=rows)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    arg = p.add_mutually_exclusive_group(required=True)
    arg.add_argument("--output", type=Path)
    arg.add_argument("--check", type=Path)
    args = p.parse_args()
    data = audit()
    if args.check:
        compare(read_json(args.check), data)
    else:
        with args.output.open("x") as f:
            json.dump(data, f, indent=2)
            f.write("\n")
    print("Path enumeration", data["checked"], "Single and widened menus", data["totals"])
