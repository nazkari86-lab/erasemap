"""Offline verification of schedules, controls, manifests and per-example answers."""

import argparse
import csv
import hashlib
import itertools
import json
import random
import re
import sys
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
D = ROOT / "benchmark/scale16"
SPECS = {
    "smol": (1711376384, 2048, 8192, "model.layers.23.mlp.down_proj"),
    "vlm": (2246272880, 2048, 8192, "model.text_model.layers.23.mlp.down_proj"),
    "pythia": (2775208960, 2560, 10240, "gpt_neox.layers.31.mlp.dense_4h_to_h"),
}
HEADER = (
    "model,system,seed,mode,phase,group,n,reused,steps,before_ok,refit_ok,repair_ok,stale_ok,"
    "before_diff,repair_diff,stale_diff,abs_gap_ppm,gray_ok,swap_ok,swap_changed"
).split(",")


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def digest(s):
    check(isinstance(s, str) and re.fullmatch("[a-f0-9]{64}", s), "bad digest")
    return s


def sig(x):
    return sha(json.dumps(x, separators=(",", ":"), sort_keys=True, allow_nan=False).encode())


def same(a, b, msg):
    check(sig(a) == sig(b), msg)


@cache
def samples(visual):
    if visual:
        raw = json.loads((D.parent / "vision16/results.json").read_bytes())["labels"]
        inputs = [list(map(int, raw[:60000])), list(map(int, raw[60000:]))]
        for labels, name in zip(inputs, ("train", "t10k"), strict=True):
            pins = json.loads((D.parent / "vision16/pins.json").read_bytes())
            check(
                sha(bytes(labels))
                == pins["files"][name + "-labels-idx1-ubyte.gz"]["payload_sha256"],
                "labels",
            )
        counts = (12, 8)
        classes = 10
    else:
        raw = (D.parent / "bank77/source.json").read_bytes()
        check(
            sha(raw) == "777a6c226446556ac7a7bb047bff4dcb05dad09391c66a50eb54fb7489016bbf", "bank"
        )
        bank = json.loads(raw)
        inputs = [bank["train_labels"], bank["labels"]]
        counts = (6, 2)
        classes = 77
    result = []
    for part, (labels, k) in enumerate(zip(inputs, counts, strict=True)):
        gen = random.Random(1600 + part)
        groups = [[] for _ in range(classes)]
        for i, c in enumerate(labels):
            groups[c].append(i)
        picked = []
        for choices in groups:
            picked.extend(gen.sample(choices, k))
        gen.shuffle(picked)
        result.extend([part, i, labels[i]] for i in picked)
    return result


@cache
def optimum(n):
    # Direct enumeration rather than the planner's convex hull recurrence.
    return max(
        sum((b - a) * (n - 16 * b) for a, b in zip((0, *pts[:-1]), pts, strict=True))
        for pts in itertools.combinations(range(1, (n + 15) // 16), 4)
    )


def schedule(seed, n, plan):
    points = plan["points"]
    check(
        len(points) == 4
        and sorted(set(points)) == points
        and 0 < points[0] <= points[-1] < (n + 15) // 16,
        "points",
    )
    slots = plan["servers"]
    for row, k in zip(slots, [3, 3, 2], strict=True):
        check(len(set(row)) == len(row) <= k, "quota")
    for i in range(3):
        check(set(points) == set(slots[i - 1] + slots[i - 2]), "one outage")
    saved = sum(max(t for t in [0, *points] if t <= i // 16) for i in range(n))
    check(saved == optimum(n), "suboptimal copies")
    same(
        plan,
        dict(
            capacity=4,
            points=points,
            servers=slots,
            saved=saved,
            replay=((n + 15) // 16) * n - saved,
            weight=n,
        ),
        "plan",
    )
    batches = []
    for j in range(6):
        perm = list(range(n))
        random.Random(seed + j).shuffle(perm)
        if j == 0:
            late = random.Random(1000 + seed).sample(perm[n // 2 :], 12)
        batches.extend(perm[i : i + 16] for i in range(0, n, 16))
    return batches, {
        "single": late[:1],
        "late": late,
        "global": random.Random(2000 + seed).sample(range(n), 12),
    }


def snapshot(a):
    check(len(a["weights"]) == 4 and len(set(a["weights"])) == 4, "four trainable tensors")
    for x in [*a["weights"], a["adam"]]:
        digest(x)


def control(arms, initial):
    check(set(arms) == {"before", "repair", "stale", "refit"}, "arms")
    same(arms["repair"], arms["refit"], "mismatch with clean refit")
    for branch in arms.values():
        check(set(branch) == {"now", "next"}, "continuation")
        for moment in branch.values():
            snapshot(moment)
            for a, b in zip(moment["weights"], initial["weights"], strict=True):
                check(a != b, "unchanged tensor")
        for f in ["weights", "adam", "logits"]:
            check(branch["now"][f] != branch["next"][f], "inactive step")
    old, ref, stale = [arms[name]["now"] for name in ("before", "refit", "stale")]
    for f in ["weights", "adam", "logits"]:
        check(ref[f] != old[f], "inactive exclusion")
    same(stale, dict(ref, adam=old["adam"]), "stale control")
    for f in ["weights", "adam", "logits"]:
        check(arms["refit"]["next"][f] != arms["stale"]["next"][f], "stale continuation")


def image_controls(pred, labels, n):
    groups = [[i for i in range(n, len(labels)) if labels[i] == c] for c in range(10)]
    swap = {
        i: j for c, g in enumerate(groups) for i, j in zip(g, groups[(c + 1) % 10], strict=True)
    }
    return (
        sum(labels[i] == pred[-1] for i in swap),
        sum(pred[j] == labels[i] for i, j in swap.items()),
        sum(pred[j] != pred[i] for i, j in swap.items()),
    )


def validate(data):
    m = data["meta"]
    name = m["model"]
    visual = name == "vlm"
    n, classes = (120, 10) if visual else (462, 77)
    labels = [r[2] for r in samples(visual)]
    count = len(labels)
    same(m["inputs"], samples(visual), "sample selection")
    params, w, z, layer = SPECS[name]
    same(
        [m["params"], m["projection"], m["eps"], data["trainable"]],
        [params, layer, 1e-5, 16 * (z + w) + classes * (w + 1)],
        "architecture",
    )
    size = count + int(visual)
    shapes = {"h": [size, w], "z": [size, z], "norm_weight": [w]}
    if name == "pythia":
        shapes["norm_bias"] = [w]
    same(m["shapes"], shapes, "feature shapes")
    pins = (D / "pins.json").read_bytes()
    check(sha(pins) == "4e8ce4234f72547f016406eb0b846701e3648351d0a8112115006920844bbabc", "pins")
    same(m["weights"], json.loads(pins)[name], "model revision")
    for current, file in [
        (m["code"], "experiments/scale16.py"),
        (data["trainer"], "experiments/scale_replay.py"),
        (data["reference"], "scripts/scale_reference.py"),
    ]:
        check(current == sha((ROOT / file).read_bytes()), "source file")
    digest(m["features"])
    answers = data["answers"]
    used = set()
    for h, a in answers.items():
        digest(h)
        check(len(a["pred"]) == size and len(a["ppm"]) == count, "answer length")
        check(all(type(i) is int and 0 <= i < classes for i in a["pred"]), "class")
        for y, b, p in zip(labels, a["pred"][:count], a["ppm"], strict=True):
            check(type(p) is int and 0 <= p <= 1000000, "confidence")
            check(p >= 1000000 // classes if b == y else p <= 500000, "inconsistent probability")
    result = []
    same([r["seed"] for r in data["runs"]], [13, 37, 71], "seed set")
    for r in data["runs"]:
        seed = r["seed"]
        snapshot(r["initial"])
        rows, cases = schedule(seed, n, r["plan"])
        check(set(r["cases"]) == set(cases), "case set")
        baseline = None
        for mode, ids in cases.items():
            case = r["cases"][mode]
            same(case["gone"], ids, "exclusions")
            keep = [i for i in range(n) if i not in ids]
            extra = keep[:16]
            rows2 = [list(filter(set(keep).__contains__, b)) for b in rows]
            first = next(t for t, b in enumerate(rows) if set(ids).intersection(b))
            cut = max(i for i in [0, *r["plan"]["points"]] if i <= first)
            same(
                [case[k] for k in ("first", "cut", "rows", "extra")],
                [first, cut, sig(rows2), extra],
                "unsafe replay",
            )
            snapshot(case["checkpoint"])
            same(case["reference"], case["checkpoint"], "prefix")
            if cut == 0:
                same(case["checkpoint"], r["initial"], "initialization")
            arms = case["arms"]
            control(arms, r["initial"])
            baseline = baseline or arms["before"]["now"]
            same(arms["before"]["now"], baseline, "common starting model")
            for phase in ("now", "next"):
                preds = []
                probs = []
                for arm in ("before", "refit", "repair", "stale"):
                    obj = arms[arm][phase]
                    h = obj["logits"]
                    used.add(h)
                    a = answers[h]
                    check(sig(a) == obj["answers"], "answer hash")
                    preds.append(a["pred"])
                    probs.append(a["ppm"])
                for group, ix in [("removed", ids), ("retained", keep), ("test", range(n, count))]:
                    correct = [sum(pred[i] == labels[i] for i in ix) for pred in preds]
                    diff = [
                        sum(pred[i] != preds[1][i] for i in ix)
                        for pred in (preds[0], preds[2], preds[3])
                    ]
                    gap = sum(abs(probs[0][i] - probs[1][i]) for i in ix)
                    controls = (
                        image_controls(preds[1], labels, n)
                        if visual and group == "test"
                        else ("", "", "")
                    )
                    result.append(
                        [
                            name,
                            data["system"],
                            seed,
                            mode,
                            phase,
                            group,
                            len(ix),
                            cut,
                            len(rows),
                            *correct,
                            *diff,
                            gap,
                            *controls,
                        ]
                    )
    check(used == set(answers), "unused answer")
    return result


def single_trials(record, key):
    src = json.loads((D / (key + "-Darwin.json")).read_bytes())
    same(
        [record["model"], record["scale"], record["features"], record["code"]],
        [
            key,
            131072,
            src["meta"]["features"],
            sha((ROOT / "experiments/scale_all.py").read_bytes()),
        ],
        "all source",
    )
    digest(record["codes"])
    sample = samples(key == "vlm")
    tests = [r[2] for r in sample if r[0]]
    n = len(sample) - len(tests)
    k = len(set(tests))
    all_rows = record["trials"]
    same([x["omit"] for x in all_rows], list(range(n)), "missing row")
    old = record["before"]
    seen = set()
    for row in all_rows:
        i = row["omit"]
        ref = row["clean"]
        same(ref, row["repair"], "wrong state")
        for arm in (ref, old):
            digest(arm["state"])
            digest(arm["scores"])
        check(ref["state"] != old["state"] and ref["scores"] != old["scores"], "inactive")
        seen.add(ref["state"])
        seq = [old["pred"], ref["pred"], row["stale"]]
        for pred in seq:
            check(
                len(pred) == len(tests) and all(type(x) is int and 0 <= x < k for x in pred),
                "prediction",
            )
        cols = [sum(x == y for x, y in zip(a, tests, strict=True)) for a in seq]
        changes = [sum(x != y for x, y in zip(a, seq[1], strict=True)) for a in (seq[0], seq[2])]
        yield [key, i, sample[i][1], sample[i][2], len(tests), *cols, *changes]
    check(len(seen) == n, "reused state")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="*", type=Path)
    parser.add_argument("--all", action="store_true")
    args = parser.parse_args()
    if args.all:
        out = csv.writer(sys.stdout, lineterminator="\n")
        out.writerow(
            "model,row,source_id,class,n,original_ok,clean_ok,stale_ok,original_diff,stale_diff".split(
                ","
            )
        )
        for path in args.files or [D / f"{k}-all.json" for k in SPECS]:
            out.writerows(single_trials(json.loads(path.read_bytes()), path.name.split("-")[0]))
        return
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(HEADER)
    for path in args.files or [
        D / f"{k}-{host}.json" for k in SPECS for host in ("Darwin", "Linux")
    ]:
        data = json.loads(path.read_bytes())
        if not args.files:
            check(path.stem == data["meta"]["model"] + "-" + data["system"], "host")
        writer.writerows(validate(data))


if __name__ == "__main__":
    main()
