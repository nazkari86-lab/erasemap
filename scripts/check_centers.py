"""Recount exploratory baselines including stale feature scaling. No ML dependencies."""

import csv
import json
import sys
from pathlib import Path

if __package__:
    from scripts.check_scale16 import SPECS, D, check, digest, same, samples, sha
else:
    import runpy

    audit = runpy.run_path(str(Path(__file__).with_name("check_scale16.py")))
    D, SPECS, check, digest, same, samples, sha = (
        audit[k] for k in ("D", "SPECS", "check", "digest", "same", "samples", "sha")
    )


def rows(m, key):
    reference = json.loads((D / (key + "-Darwin.json")).read_bytes())
    same(
        [m["model"], m["features"], m["code"]],
        [
            key,
            reference["meta"]["features"],
            sha((D.parents[1] / "experiments/scale_centers.py").read_bytes()),
        ],
        "source",
    )
    tests = [r[2] for r in samples(key == "vlm") if r[0]]
    classes = len(set(tests))
    methods = ["h-cos", "h-std", "z-cos", "z-std"]
    check(set(m["results"]) == set(methods), "all methods")
    for method in methods:
        r = m["results"][method]
        scale = method.endswith("std")
        expected = [f"{s}-{mode}" for s in (13, 37, 71) for mode in ("single", "late", "global")]
        check(set(r["cases"]) == set(expected), "requests")
        before = r["before"]
        for case in expected:
            t = r["cases"][case]
            ref, stale = t["refit"], t["stale"]
            for a in (before, ref, stale):
                for h in [a["logits"], *a["state"]]:
                    digest(h)
                check(len(a["state"]) == (3 if scale else 1), "state")
                check(
                    len(a["pred"]) == len(tests)
                    and all(type(j) is int and 0 <= j < classes for j in a["pred"]),
                    "class",
                )
            if scale:
                check(ref["state"][1:] != before["state"][1:] == stale["state"][1:], "stale scale")
            else:
                same(stale, ref, "unscaled control")
            values = [
                sum(i == j for i, j in zip(a["pred"], tests, strict=True))
                for a in (before, ref, stale)
            ]
            differences = [
                sum(i != j for i, j in zip(a["pred"], ref["pred"], strict=True))
                for a in (before, stale)
            ]
            yield [key, method, case, len(tests), *values, *differences]


if __name__ == "__main__":
    out = csv.writer(sys.stdout, lineterminator="\n")
    out.writerow(
        "model,method,case,n,before_ok,refit_ok,stale_ok,before_diff,stale_diff".split(",")
    )
    for model in sys.argv[1:] or SPECS:
        path = D / (model + "-centers.json")
        out.writerows(rows(json.loads(path.read_bytes()), model))
