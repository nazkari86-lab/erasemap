"""Audit published BANKING77 evidence with Python 3.11+ and no project imports.

The release and pinned manifest are the offline trust anchors. --github
also downloads and verifies Actions artifacts while GitHub still retains them.
Nothing in this program loads a model or reconstructs an unreported tensor.
"""

import argparse
import csv
import hashlib
import io
import json
import random
import re
import subprocess
import sys
import zipfile
from collections import Counter
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "benchmark"
D = ROOT / "diagnosis77"
E = D / "evidence"
MANIFEST = "0178afe740b633c529617a981774f378c6cff3ae8b77fdbb89d4323a291756c0"
DRIVER = "4a9cb1750410c8aad653c0b3132e032f993c6acbcf1bf5106d3f09a2aa4558d4"
LOADER = "794b704b6f289bea708a81f2e4be4739a8c56290b5e9ae1e9aa4528694500a47"
TRAINER = "904c68ecad87fe18a2f77f12040f46f39ff1d133dffa0a863e960faaf18013b8"
ORACLE = "634ff1288e90f9f9940844265b9385eb27046da78fd14f319415761ba154677f"
OLD = (("topics", 13), ("topics", 37), ("topics", 71), ("early", 71))
LARGE = (("single", 13), ("topics", 37), ("early", 71))
NEW = tuple((mode, seed) for seed in (13, 37, 71) for mode in ("single", "topics", "early"))
SIZES = {
    "bert": (109541453, 201),
    "roberta": (124114253, 199),
    "cnn": (1493549, 5),
    "gru": (1518765, 11),
}


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def read(path):
    def unique(items):
        obj = dict(items)
        need(len(items) == len(obj), "Duplicate field")
        return obj

    return json.loads(path.read_bytes(), object_pairs_hook=unique)


def digest(s):
    need(isinstance(s, str) and re.fullmatch("[0-9a-f]{64}", s), "Invalid digest")


def github(origin):
    def api(path):
        return subprocess.check_output(
            ["gh", "api", "repos/nazkari86-lab/erasemap/actions/" + path], timeout=90
        )

    key = str(origin["id"])
    meta = json.loads(api("artifacts/" + key))
    run = meta["workflow_run"]
    need(
        (run["id"], run["head_sha"], meta["name"], meta["digest"])
        == (origin["run"], origin["head"], origin["name"], "sha256:" + origin["digest"]),
        "Remote metadata",
    )
    data = api("artifacts/" + key + "/zip")
    need(sha(data) == origin["digest"], "Remote archive")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        need(sorted(z.namelist()) == sorted(origin["files"]), "Archive inventory")
        for name, value in origin["files"].items():
            need(sha(z.read(name)) == value, "Archive file")


def inventory(online):
    manifest = D / "manifest.json"
    need(sha(manifest.read_bytes()) == MANIFEST, "Manifest differs from release")
    entries = read(manifest)
    for name, expected in entries.items():
        need(sha((ROOT / name).read_bytes()) == expected, "File changed: " + name)
    origin_files = Counter()
    reported = Counter()
    for path in sorted(E.rglob("*.json")):
        need(path.relative_to(ROOT).as_posix() in entries, "Unexpected file")
        if path.parent == E / "origin":
            source = read(path)
            origin_files.update(source["files"].values())
            if online:
                github(source)
        elif E / "transfer/mac" not in path.parents:
            reported[sha(path.read_bytes())] += 1
    need(reported == origin_files, "Evidence differs from Actions inventory")


@cache
def corpus():
    c = read(ROOT / "bank77/source.json")
    need(len(set(c["names"])) == len(c["names"]) == 77, "Classes")
    need(Counter(c["labels"]) == dict.fromkeys(range(77), 40), "Test labels")
    need(
        len(c["train_labels"]) == 10003 and set(c["train_labels"]) == set(range(77)), "Train labels"
    )
    return c


@cache
def order(seed):
    labels = corpus()["train_labels"]
    lengths = read(ROOT / "bank77/lengths.json")
    groups = [[] for _ in range(77)]
    for i, k in enumerate(labels):
        groups[k].append(i)
    left, right = [], []
    for group in groups:
        group.sort(key=lambda j: sha(f"{seed}/{j}".encode()))
        split = len(group) // 5
        right.extend(group[:split])
        left.extend(group[split:])
    batches = []
    for part, segment in enumerate([left, right]):
        for epoch in (0, 1):
            rng = random.Random(10 * (seed + part) + epoch)
            rows = list(segment)
            rng.shuffle(rows)
            rows.sort(key=lengths.__getitem__)
            blocks = [rows[i : i + 32] for i in range(0, len(rows), 32)]
            rng.shuffle(blocks)
            batches.extend(blocks)
    need((len(left), len(right), len(batches)) == (8033, 1970, 628), "Schedule shape")
    return groups, left, batches


@cache
def design(series, mode, seed):
    if series == "new":
        pulse, number = read(D / "pulse.json"), 6773120
    elif mode == "early":
        pulse, number = read(ROOT / "random77/early.json"), 6771061
    else:
        pulse, number = read(ROOT / "random77/pulse.json"), 6771052
    salt = sha(bytes.fromhex(pulse["signature"]))
    need(pulse["randomness"] == salt and pulse["round"] == number, "Draw identity")
    return build(mode, seed, number, salt)


def build(mode, seed, number, salt):
    groups, early, batches = order(seed)
    choices = groups if mode == "topics" else [early if mode == "early" else range(10003)]

    def rank(j):
        return sha(f"random77/{salt}/{seed}/{mode}/{j}".encode()), j

    excluded = [min(group, key=rank) for group in choices]
    drop = set(excluded)
    rows = [[j for j in b if j not in drop] for b in batches]
    first = next(i for i, b in enumerate(rows) if b != batches[i])
    pivot = 504 if first >= 504 else 0
    cut = first - (first - pivot) % 32
    more = sorted(set(early) - drop, key=lambda j: sha(f"continuation/{seed}/{j}".encode()))[:32]
    need(
        Counter(j for b in rows for j in b) == dict.fromkeys(set(range(10003)) - drop, 2),
        "Exposure count",
    )
    need(not drop.intersection(more) and len(more) == 32 and all(rows), "Empty or leaked batch")
    fields = dict(
        round=number,
        randomness=salt,
        first=first,
        cut=cut,
        excluded=excluded,
        continuation=more,
        schedule=sha(json.dumps(rows, separators=(",", ":")).encode()),
        corpus=corpus()["corpus"],
    )
    return fields, rows


def fields(obj, expected):
    for k, v in expected.items():
        need(obj[k] == v and type(obj[k]) is type(v), "Wrong " + k)


def validate_states(a, b, *, cross_host=False):
    observed = {}
    for obj, arm in ((a, "repair"), (b, "refit")):
        need(obj["arm"] == arm, "Swapped reports")
        cp = obj["checkpoint"]
        need(set(cp) == {"weights", "optimizer"}, "Checkpoint")
        for key in cp:
            digest(cp[key])
            need(obj["now"][key] != obj["next"][key], "Missing update")
        stages = (
            ("now", "next")
            if arm == "refit"
            else ("original", "now", "next", "stale_now", "stale_next")
        )
        for stage in stages:
            z = obj[stage]
            for name in ("weights", "optimizer", "logits"):
                digest(z[name])
            pred = z["pred"]
            need(
                len(pred) == 3080 and all(type(i) is int and 0 <= i < 77 for i in pred),
                "Predictions",
            )
            need(observed.setdefault(z["logits"], pred) == pred, "Contradictory predictions")
            score = sum(i == j for i, j in zip(pred, corpus()["labels"], strict=True))
            need(type(z["correct"]) is int and z["correct"] == score, "Incorrect score")
    fields(a["stale_now"], dict(a["now"], optimizer=a["original"]["optimizer"]))
    need(a["original"]["optimizer"] != a["now"]["optimizer"], "Invalid control")
    for key in ("weights", "optimizer", "logits"):
        need(a["stale_next"][key] not in (a["stale_now"][key], a["next"][key]), "Inactive control")
    if cross_host:
        for field in ("weights", "optimizer"):
            need(
                a["checkpoint"][field] != b["checkpoint"][field], "Cross-host drift not reproduced"
            )
    else:
        for k in ("checkpoint", "now", "next"):
            need(a[k] == b[k], "Mismatch at " + k)


def difference(x, y):
    return sum(i != j for i, j in zip(x["pred"], y["pred"], strict=True))


def compare(arch, platform, series, mode, seed, a, b, *, reviewer_draw=None):
    if series == "blind":
        digest(reviewer_draw)
        need(arch in {"cnn", "gru"}, "Unsupported blind model")
        plan, rows = build(mode, seed, None, reviewer_draw)
    else:
        need(reviewer_draw is None, "Unexpected custom draw")
        plan, rows = design(series, mode, seed)
    size, tensors = SIZES[arch]
    cut = plan["cut"]
    for obj in (a, b):
        fields(obj, dict(mode=mode, seed=seed))
        if arch in ("cnn", "gru"):
            fields(obj, dict(arch=arch, series=series, count=size, more=plan["continuation"]))
            fields(obj, {k: plan[k] for k in ("schedule", "excluded", "cut", "corpus")})
            changed = obj["changed"]
            need(
                len(changed) == tensors and min(changed) > 0 and sum(changed) <= size,
                "Frozen tensors",
            )
        else:
            c = obj["common"]
            fields(c, dict(plan, trainable=size, train=10003, test=3080, empty=[]))
            if series in ("new", "rerun"):
                fields(c, dict(code=TRAINER))
            fields(c, {k: corpus()[k] for k in ("labels", "names", "original")})
            fields(obj["coverage"], dict(tensors=tensors, layers=12))
            need(tensors <= obj["coverage"]["changed"] <= size, "Changed weights")
            for tag, part in (("prefix_cost", rows[:cut]), ("fit", rows[cut:])):
                fields(obj[tag], dict(steps=len(part), exposures=sum(map(len, part))))
            if series == "new":
                fields(obj["experiment"], dict(model=arch, threads=4, loader=LOADER, driver=DRIVER))
                fields(c, dict(protocol=sha((D / "large.md").read_bytes())))
    validate_states(a, b)
    if arch in ("bert", "roberta"):
        fields(a["base_coverage"], dict(tensors=tensors, layers=12))
        need(tensors <= a["base_coverage"]["changed"] <= size, "Baseline tensors")
        need(a["stale_gap"] > 0, "No stale gap")
        fields(a["old_cost"], dict(steps=628 - cut, exposures=sum(map(len, order(seed)[2][cut:]))))
    if arch in ("cnn", "gru"):
        need(a["torch"].startswith("2.12.0"), "PyTorch version")
        fields(a, {k: v for k, v in b.items() if k != "arm"})
    else:
        fields(a, {k: b[k] for k in ("coverage", "environment")})
        skip = {"code", "draw_code"} if series == "old" else set()
        fields(a["common"], {k: v for k, v in b["common"].items() if k not in skip})
        if series == "new":
            fields(a, dict(experiment=b["experiment"]))
    return [
        arch,
        platform,
        series,
        mode,
        seed,
        len(plan["excluded"]),
        plan["first"] + 1,
        cut,
        628 - cut,
        a["now"]["correct"],
        a["next"]["correct"],
        difference(a["now"], b["now"]),
        difference(a["next"], b["next"]),
        difference(a["next"], a["stale_next"]),
    ]


def crossover(test):
    observed = test["measurements"]
    raw, copy = observed["raw"], observed["copy"]
    fields(raw, dict(offset=56, bias=56))
    fields(copy, dict(offset=0, bias=0, input=raw["input"]))
    need(observed["restored"] == raw, "Failure to reverse intervention")
    need(observed["weight_only"] == dict(copy, bias=56), "Matrix-only change")
    need(observed["undo_copy"] == dict(raw, bias=0), "Reverse change")
    for tag in ("dense", "logits", "gradient"):
        digest(raw[tag])
        digest(copy[tag])
        need(raw[tag] != copy[tag], "No measured difference in " + tag)
    for key in ("1", "4"):
        v = test["probe"][key]
        need(0 < v["changed"] <= 768 and v["maximum"] > 0, "No linear effect")
        fields(v, dict(raw=raw["dense"], aligned=copy["dense"]))


def historic(mode, seed):
    trial = mode + str(seed) + ".json"
    folder = ROOT / f"random77/random-{mode}-{seed}"
    a, b = read(folder / "repair.json"), read(folder / "refit.json")
    t = read(E / "trace" / trial)
    x = read(E / "isolate" / trial)
    fixed = read(E / "layout" / trial)
    c, rows = design("old", mode, seed)
    fields(b["common"], c)
    fields(
        t,
        dict(
            mode=mode,
            seed=seed,
            cut=c["cut"],
            schedule=c["schedule"],
            threads=4,
            checkpoint=a["checkpoint"],
            old_checkpoint=True,
            offsets=[{"56": 199, "0": 2}, {"0": 201}],
        ),
    )
    need(b["checkpoint"] == t["checkpoint"], "Pre-existing drift")
    fields(fixed["layout_test"], dict(threads=4, cpu=t["cpu"], alignment=64))
    for tag in ("now", "next"):
        need(
            t[tag] == [b[tag], a[tag]] and t["old_" + tag] == [True, True], "Archive not reproduced"
        )
        need(
            all(
                u != v
                for u, v in [(a[tag][k], b[tag][k]) for k in ("weights", "optimizer", "logits")]
            ),
            "Historical states should differ",
        )
    n = next(j for j in range(c["cut"], 628) if len(rows[j]) == 1)
    need(rows[n] == [7310] and 7310 not in c["excluded"], "Unexpected singleton")
    fields(
        x,
        dict(
            smoke=False,
            cpu=t["cpu"],
            torch=t["torch"],
            mode=mode,
            seed=seed,
            schedule=c["schedule"],
            step=n + 1,
            kept=rows[n],
        ),
    )
    first = t["trace"]
    fields(
        first,
        dict(
            step=n + 1,
            logits_equal=False,
            losses=[x["measurements"][k]["loss"] for k in ("raw", "copy")],
        ),
    )
    for d in [first["grad"], *[first["updates"][k] for k in ("weight", "exp_avg", "exp_avg_sq")]]:
        need(d["count"] > 0 and d["maximum"] > 0, "Missing gradient or update")
    crossover(x)
    return [
        *compare("bert", "linux", "old", mode, seed, a, fixed),
        n + 1,
        difference(a["now"], b["now"]),
        difference(a["next"], b["next"]),
        x["probe"]["4"]["changed"],
    ]


def controls():
    files = list((E / "kernels").glob("*.json"))
    need(len(files) == 8, "Probe count")
    hit = 0
    for path in files:
        result = read(path)
        expected = {(t, n) for t in (1, 4) for n in (1, 18, 29, 30, 31, 32)}
        for case in result["cases"]:
            expected.remove((case["threads"], case["batch"]))
            row = case["linear"]
            a, b, c, d, e, f = row["hashes"]
            need(a == c == d == f and b == e, "Bias or reversal control failed")
            effect = case["batch"] == 1 and "AMD" in result["cpu"]
            need((a != b) == effect and (row["max"] > 0) == effect, "Size control")
            need(row["neq"] == (591 if effect else 0), "Unexpected synthetic result")
        need(not expected, "Incomplete controls")
        hit += int("AMD" in result["cpu"])
    need(hit == 5, "CPU mix")


def cross_host():
    """Different machines, comparable schedules, incompatible starting states."""
    for seed in (13, 37, 71):
        a, b = [read(E / f"cross/bank-{arm}-{seed}/result.json") for arm in ("repair", "refit")]
        groups, early, batches = order(seed)
        exclude = [group[0] for group in groups]
        need(set(early).isdisjoint(exclude), "Invalid prefix")
        rows = [[j for j in batch if j not in exclude] for batch in batches]
        more = sorted(early, key=lambda j: sha(f"continuation/{seed}/{j}".encode()))[:32]
        need(a["common"] == b["common"] and a["seed"] == b["seed"] == seed, "Cross-host inputs")
        fields(
            a["common"],
            dict(
                schedule=sha(json.dumps(rows, separators=(",", ":")).encode()),
                continuation=more,
                excluded=exclude,
                prefix_steps=504,
                trainable=109541453,
                labels=corpus()["labels"],
                corpus=corpus()["corpus"],
            ),
        )
        validate_states(a, b, cross_host=True)
        yield [
            seed,
            504,
            "BASELINE_DRIFT",
            difference(a["now"], b["now"]),
            difference(a["next"], b["next"]),
        ]


def standalone(arch):
    b = read(E / f"oracle/{arch}-oracle/oracle.json")
    a = read(E / f"oracle/{arch}-replay/repair.json")
    plan, rows = design("new", "early", 71)
    size, tensors = SIZES[arch]
    fields(b, dict(model=arch, seed=71, mode="early", threads=4, oracle=ORACLE, count=size))
    fields(a, dict(seed=71, mode="early"))
    fields(a["experiment"], dict(model=arch, threads=4, loader=LOADER, driver=DRIVER))
    fields(
        a["common"],
        dict(
            plan,
            trainable=size,
            train=10003,
            test=3080,
            labels=corpus()["labels"],
            names=corpus()["names"],
            code=TRAINER,
        ),
    )
    fields(
        b,
        {
            k: a["common"][k]
            for k in (
                "cut",
                "tokens",
                "init",
                "schedule",
                "continuation",
                "excluded",
                "corpus",
                "round",
            )
        },
    )
    fields(a["coverage"], dict(tensors=tensors, layers=12))
    fields(a["fit"], dict(steps=468, exposures=sum(map(len, rows[160:]))))
    fields(a["prefix_cost"], dict(steps=160, exposures=sum(map(len, rows[:160]))))
    validate_states(a, dict(b, arm="refit"))
    return [
        arch,
        "linux",
        "oracle",
        "early",
        71,
        1,
        plan["first"] + 1,
        160,
        468,
        a["now"]["correct"],
        a["next"]["correct"],
        0,
        0,
        difference(a["next"], a["stale_next"]),
        "",
        "",
        "",
        "",
    ]


def reports():
    controls()
    for mode, seed in OLD:
        yield historic(mode, seed)
    for platform in ("mac", "linux"):
        for arch in ("cnn", "gru"):
            for series, pairs in (("old", OLD), ("new", NEW)):
                for mode, seed in pairs:
                    folder = E / f"transfer/{platform}/{arch}-{seed}"
                    a, b = [
                        read(folder / f"{series}-{mode}-{arm}.json") for arm in ("repair", "refit")
                    ]
                    yield compare(arch, platform, series, mode, seed, a, b) + [""] * 4
    for mode, seed in NEW:
        folder = E / f"rerun/random-{mode}-{seed}"
        a, b = [read(folder / f"{arm}.json") for arm in ("repair", "refit")]
        archive = read(ROOT / f"random77/random-{mode}-{seed}/repair.json")
        fields(
            a["common"],
            {k: v for k, v in archive["common"].items() if k not in ("code", "draw_code")},
        )
        need(a["common"] == b["common"], "Inconsistent refit")
        yield compare("bert", "linux", "rerun", mode, seed, a, b) + [""] * 4
    for arch in ("bert", "roberta"):
        yield standalone(arch)
        for mode, seed in LARGE:
            folder = E / f"large/{arch}-{mode}"
            a, b = [read(folder / f"{arm}.json") for arm in ("repair", "refit")]
            yield compare(arch, "linux", "new", mode, seed, a, b) + [""] * 4


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--github", action="store_true", help="Verify original archives using gh")
    p.add_argument("--cross-host", action="store_true", help="Only the incompatible-host controls")
    args = p.parse_args()
    inventory(args.github)
    negative = list(cross_host())
    if args.cross_host:
        out = csv.writer(sys.stdout, lineterminator="\n")
        out.writerow(["seed", "checkpoint", "status", "diff_now", "diff_next"])
        out.writerows(negative)
        return
    rows = list(reports())
    need(len(rows) == 73, "Missing cases")
    out = csv.writer(sys.stdout, lineterminator="\n")
    out.writerow(
        "model,platform,series,mode,seed,excluded,first_step,checkpoint,replay,"
        "correct,correct_next,diff_now,diff_next,stale_diff,first_gap,"
        "old_diff_now,old_diff_next,dense_changed".split(",")
    )
    out.writerows(rows)


if __name__ == "__main__":
    main()
