"""Offline audit of test-set isolation, paired scores, and locked method choices."""

import csv
import json
import random
import sys
from pathlib import Path

if __package__:
    from scripts.check_scale16 import ROOT, D, check, digest, same, samples, sha
else:
    import runpy

    audit = runpy.run_path(str(Path(__file__).with_name("check_scale16.py")))
    D, ROOT, check, digest, same, samples, sha = (
        audit[k] for k in ("D", "ROOT", "check", "digest", "same", "samples", "sha")
    )

RULES = {"smol": ("z", 77, 4), "pythia": ("h", 77, 4), "vlm": ("h", 10, 8)}


def expected(key):
    _, k, each = RULES[key]
    mask = {i for split, i, _ in samples(key == "vlm") if split}
    if k == 77:
        corpus = json.loads((D.parent / "bank77/source.json").read_bytes())
        mask.update(corpus["overlap_norm"])
        labels = corpus["labels"]
    else:
        labels = list(
            map(
                int, json.loads((D.parent / "vision16/results.json").read_bytes())["labels"][60000:]
            )
        )
    groups = [[] for _ in range(k)]
    for i, y in enumerate(labels):
        if i not in mask:
            groups[y].append(i)
    gen = random.Random(161617)
    ids = []
    for group in groups:
        ids.extend(gen.sample(group, each))
    gen.shuffle(ids)
    return ids, [labels[i] for i in ids]


def verify(data, key):
    field, k, _ = RULES[key]
    ids, labels = expected(key)
    ref = json.loads((D / f"{key}-Darwin.json").read_bytes())
    same(
        [data["field"], data["model"], data["earlier"], data["code"]],
        [
            field,
            key,
            ref["meta"]["features"],
            sha((ROOT / "experiments/scale_confirm.py").read_bytes()),
        ],
        "frozen method",
    )
    parts = data["inputs"]
    same(
        [p["task"] for p in parts],
        ["vlm0", "vlm1", "vlm2", "vlm3"] if key == "vlm" else [key],
        "tasks",
    )
    for p in parts:
        check(p["code"] == sha((ROOT / "experiments/scale_holdout.py").read_bytes()), "extraction")
        same(p["model"], ref["meta"]["weights"], "model")
        digest(p["features"])
    same([i for p in parts for i in p["ids"]], ids, "new IDs")

    def grade(obj):
        digest(obj["scores"])
        answers = obj["pred"]
        check(
            len(answers) == len(labels) and all(type(i) is int and 0 <= i < k for i in answers),
            "class range",
        )
        return sum(a == b for a, b in zip(answers, labels, strict=True))

    base = grade(data["base"])
    same([r["seed"] for r in data["runs"]], [13, 37, 71], "seeds")
    for run, old in zip(data["runs"], ref["runs"], strict=True):
        check(set(run["cases"]) == set(old["cases"]), "cases")
        for mode, case in run["cases"].items():
            earlier = old["cases"][mode]
            same(case["gone"], earlier["gone"], "exclusion")
            same(case["repair"], case["refit"], "test agreement")
            values = []
            for arm, stage in [
                ("before", "now"),
                ("repair", "now"),
                ("refit", "now"),
                ("repair", "next"),
                ("refit", "next"),
            ]:
                s = case[arm] if arm == "before" else case[arm][stage]
                old_state = earlier["arms"][arm][stage]
                for f in ["weights", "adam"]:
                    same(s[f], old_state[f], "same state")
                values.append(grade(s))
            changes = sum(
                a != b
                for a, b in zip(case["before"]["pred"], case["repair"]["now"]["pred"], strict=True)
            )
            yield [
                key,
                field,
                run["seed"],
                mode,
                len(ids),
                base,
                grade(case["center"]),
                *values,
                changes,
            ]


if __name__ == "__main__":
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(
        (
            "model,field,seed,mode,n,center_before,center_after,before,repair,refit,repair_next,refit_next,changed"
        ).split(",")
    )
    for key in RULES:
        writer.writerows(verify(json.loads((D / f"{key}-holdout.json").read_bytes()), key))
