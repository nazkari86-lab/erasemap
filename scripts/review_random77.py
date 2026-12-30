"""Read a BERT77 review bundle in isolation. No EraSeMap, PyTorch or Internet required."""

import argparse
import csv
import hashlib
import json
import math
import random
import sys
from collections import Counter
from pathlib import Path

PRIMARY = "d55e4f24434647da8ee51ceff1cc55c03b7e444e36f1e682f4b270c82f990883"
REPEAT = "111d5ee5cddae1031dd9683088d04cdc11b4869700b4912a10eb7b91019ec728"
PREFIX = [(name, s) for name in ("single", "early", "topics") for s in (13, 37, 71)]


def check(ok, message):
    if not ok:
        raise ValueError(message)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def read(p):
    def unique(items):
        data = dict(items)
        check(len(data) == len(items), "Duplicate field")
        return data

    return json.loads(p.read_bytes(), object_pairs_hook=unique)


def schedule(labels, lengths, seed):
    """Construct sorted buckets by scanning a single global order; shuffle starts."""
    topics = [[] for _ in range(77)]
    for i in sorted(range(10003), key=lambda j: sha(f"{seed}/{j}".encode())):
        topics[labels[i]].append(i)
    left = [i for group in topics for i in group[len(group) // 5 :]]
    right = [i for group in topics for i in group[: len(group) // 5]]
    steps = []
    for group, base in ((left, seed), (right, seed + 1)):
        for epoch in (0, 1):
            rng = random.Random(base * 10 + epoch)
            order = list(group)
            rng.shuffle(order)
            order.sort(key=lengths.__getitem__)
            starts = list(range(0, len(group), 32))
            rng.shuffle(starts)
            steps.extend(order[k : k + 32] for k in starts)
    check([len(left), len(right), len(steps)] == [8033, 1970, 628], "Batch count")
    return left, topics, steps


def analyze(root, mode, seed, repeat):
    src = read(root / "bank77/source.json")
    base = root / "random77"
    lengths = read(root / "bank77/lengths.json")
    names, y, train = src["names"], src["labels"], src["train_labels"]
    check(len(names) == len(set(names)) == 77 and len(train) == 10003, "Corpus")
    check(Counter(y) == dict.fromkeys(range(77), 40), "Incorrect test labels")
    folder = base / f"{'repeat' if repeat else 'random'}-{mode}-{seed}"
    source = read(folder / "source.json")
    for f in ["repair.json", "refit.json"]:
        check(sha((folder / f).read_bytes()) == source["files"][f], "File hash")
    a, b = read(folder / "repair.json"), read(folder / "refit.json")
    check(a["arm"] == "repair" and b["arm"] == "refit", "Swapped arms")
    check(a["common"] == b["common"] and a["environment"] == b["environment"], "Incomparable")
    check(all((rep["seed"], rep["mode"]) == (seed, mode) for rep in [a, b]), "Incorrect trial")
    if repeat:
        check(a["technical"] == b["technical"] and a["technical"]["threads"] == 1, "Threads")
    c = a["common"]
    check(
        c["names"] == names and c["labels"] == y and c["original"] == src["original"], "Test labels"
    )
    check(c["trainable"] == 109541453, "Wrong architecture")
    early = mode == "early"
    beacon = read(base / ("early.json" if early else "pulse.json"))
    check(beacon["round"] == c["round"] == (6771061 if early else 6771052), "Wrong draw")
    salt = sha(bytes.fromhex(beacon["signature"]))
    check(salt == c["randomness"] == beacon["randomness"], "Beacon digest")
    left, topics, steps = schedule(train, lengths, seed)
    pools = topics if mode == "topics" else [left if early else range(10003)]

    def key(i):
        return sha(f"random77/{salt}/{seed}/{mode}/{i}".encode()), i

    gone = [min(pool, key=key) for pool in pools]
    check(gone == c["excluded"], "Incorrect sample")
    rows = [[j for j in batch if j not in gone] for batch in steps]
    check(sha(json.dumps(rows, separators=(",", ":")).encode()) == c["schedule"], "Schedule")
    first = next(i for i, (old, new) in enumerate(zip(steps, rows, strict=True)) if old != new)
    cut = max(t for t in [*range(0, 504, 32), *range(504, 628, 32)] if t <= first)
    check((cut, first) == (c["cut"], c["first"]), "Stale checkpoint")
    more = sorted(set(left) - set(gone), key=lambda j: sha(f"continuation/{seed}/{j}".encode()))[
        :32
    ]
    check(c["continuation"] == more and len(more) == 32, "Continuation rows")
    for report in (a, b):
        check(set(report["checkpoint"]) == {"weights", "optimizer"}, "Invalid checkpoint keys")
        for field in ("weights", "optimizer"):
            value = report["checkpoint"][field]
            check(
                isinstance(value, str) and len(value) == 64 and bytes.fromhex(value).hex() == value,
                "Invalid checkpoint digest",
            )
            check(report["now"][field] != report["next"][field], "Missing update")
        for phase, batches in (("prefix_cost", rows[:cut]), ("fit", rows[cut:])):
            cost = report[phase]
            check(
                cost["steps"] == len(batches) and cost["exposures"] == sum(map(len, batches)),
                "Work",
            )
    check(all(rows) and a["fit"]["steps"] == 628 - cut, "Replay length")
    check(b["prefix_cost"]["steps"] + b["fit"]["steps"] == 628, "Reference length")
    check(
        a["stale_now"]["optimizer"] == a["original"]["optimizer"] != a["now"]["optimizer"], "AdamW"
    )
    for tag in ["weights", "logits", "pred"]:
        check(a["stale_now"][tag] == a["now"][tag], "Control has a different starting point")
    checks = ["checkpoint", "now", "next"]
    same = all(a[k] == b[k] for k in checks)

    def diff(x, z):
        return sum(i != j for i, j in zip(x["pred"], z["pred"], strict=True))

    predictions = {}

    def scores(state):
        p = state["pred"]
        check(len(p) == 3080 and all(type(v) is int and 0 <= v < 77 for v in p), "Bad predictions")
        for field in ("weights", "optimizer", "logits"):
            check(len(state[field]) == 64 and len(bytes.fromhex(state[field])) == 32, "Bad digest")
        check(
            predictions.setdefault(state["logits"], p) == p,
            "Same logits with inconsistent predictions",
        )
        hits = Counter(v for v, u in zip(y, p, strict=True) if v == u)
        check(sum(hits.values()) == state["correct"], "Wrong score")
        return [hits[k] for k in range(77)]

    by_topic = {k: scores(a[k]) for k in ("original", "now", "next", "stale_now", "stale_next")}
    scores(b["now"])
    scores(b["next"])
    check(math.isfinite(a["stale_gap"]) and a["stale_gap"] >= 0, "Invalid gap")
    pairs = [(i, y0, y1) for i, (y0, y1) in enumerate(zip(y, a["now"]["pred"], strict=True))]
    clean = sum(y0 == y1 for i, y0, y1 in pairs if i not in c["overlap_ids"])
    check(len(set(c["overlap_ids"])) == 10, "Exclusion count")
    output = dict(
        mode=mode,
        seed=seed,
        first=first,
        cut=cut,
        dropped=gone,
        source=source,
        replay=628 - cut,
        without_matches=clean,
        changed=diff(a["original"], a["now"]),
        stale=diff(a["stale_next"], a["next"]),
        stale_logit_delta=a["stale_gap"],
    )
    summary = read(base / ("repeat.json" if repeat else "summary.json"))
    check(
        len(summary) == len(PREFIX) and {(r["mode"], r["seed"]) for r in summary} == set(PREFIX),
        "Missing pairs",
    )
    record = next(r for r in summary if (r["mode"], r["seed"]) == (mode, seed))
    check(all(record[k] == v for k, v in output.items()), "Summary disagrees")
    check(same == (record["comparison"]["status"] == "MATCH"), "Incorrect verdict")
    for key, value in by_topic.items():
        check(value == record["metrics"][key]["per_label_correct"], "Incorrect per-topic score")
    changed = [diff(a[k], b[k]) for k in checks[1:]]
    check(
        changed == [record["comparison"]["changed_predictions"][k] for k in checks[1:]],
        "Wrong disagreement count",
    )
    return [
        mode,
        seed,
        first + 1,
        cut,
        628 - cut,
        int(same),
        *changed,
        a["now"]["correct"],
        b["now"]["correct"],
        clean,
        output["stale"],
    ]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("root", nargs="?", type=Path, default=Path("benchmark"))
    parser.add_argument("--repeat", action="store_true")
    args = parser.parse_args()
    filename, pin = ("repeat.json", REPEAT) if args.repeat else ("summary.json", PRIMARY)
    check(sha((args.root / "random77" / filename).read_bytes()) == pin, "Changed archive")
    rows = [analyze(args.root, m, s, args.repeat) for m, s in PREFIX]
    out = csv.writer(sys.stdout, lineterminator="\n")
    out.writerow(
        [
            "mode",
            "seed",
            "first_step",
            "checkpoint",
            "replay",
            "match",
            "diff_now",
            "diff_next",
            "correct",
            "refit_correct",
            "correct_no_overlap",
            "stale_diff",
        ]
    )
    out.writerows(rows)


if __name__ == "__main__":
    main()
