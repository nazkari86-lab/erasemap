"""Standalone, standard-library scoring of two arms, with independent CSV alignment."""

import argparse
import csv
import hashlib
import json
import math
import random
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "benchmark/bank77"
SEEDS = (13, 37, 71)
LABELS = range(77)


def require(test, msg):
    if not test:
        raise ValueError(msg)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def canonical(data):
    return sha(json.dumps(data, sort_keys=True, separators=(",", ":")).encode())


def unique(items):
    value = dict(items)
    require(len(value) == len(items), "Duplicate JSON field")
    return value


def source(folder):
    names = sorted(json.loads((folder / "categories.json").read_bytes()))
    require(len(names) == len(set(names)) == 77, "Categories")

    def parse(name):
        with (folder / (name + ".csv")).open(encoding="utf-8", newline=None) as f:
            return [(r["text"], names.index(r["category"])) for r in csv.DictReader(f)]

    train, test = parse("train"), parse("test")
    require(len(train) == 10003 and len(test) == 3080, "Split sizes")

    def norm(t):
        return " ".join(t.casefold().split())

    before = {norm(t) for t, _ in train}
    hashes = {
        p: sha((folder / p).read_bytes()) for p in ("categories.json", "test.csv", "train.csv")
    }
    return dict(
        names=names,
        corpus=canonical(train + test),
        original=hashes,
        train_labels=[v for _, v in train],
        labels=[v for _, v in test],
        overlap_norm=[i for i, (t, _) in enumerate(test) if norm(t) in before],
    )


def validate(c, seed, src):
    for tag in ("names", "corpus", "original", "labels", "overlap_norm"):
        require(c[tag] == src[tag], f"Unexpected {tag}")
    require(c["code"] == sha((ROOT / "experiments/bank77.py").read_bytes()), "Changed trainer")
    require(c["protocol"] == sha((ROOT / "benchmark/bank77.txt").read_bytes()), "Changed protocol")
    pins = {}
    for manifest in ("large_inputs", "text_inputs"):
        data = json.loads((ROOT / ("benchmark/" + manifest + ".json")).read_bytes())
        pins.update({k: v["sha256"] for k, v in data.items() if k.startswith(("bert/", "bank/"))})
    require(c["pins"] == pins, "Input pin mismatch")
    require((c["train"], c["test"], c["trainable"]) == (10003, 3080, 109541453), "Size")
    require(Counter(c["labels"]) == dict.fromkeys(LABELS, 40), "Test imbalance")
    require([src["train_labels"].count(i) for i in LABELS] == c["train_counts"], "Class count")
    # Independent derivation: sort the full corpus once then assign by label.
    ordered = sorted(range(10003), key=lambda i: sha(f"{seed}/{i}".encode()))
    buckets = [[] for _ in LABELS]
    for j in ordered:
        buckets[src["train_labels"][j]].append(j)
    require([b[0] for b in buckets] == c["excluded"], "Wrong deletion")
    prefix = [j for b in buckets for j in b[len(b) // 5 :]]
    require(c["prefix"] == len(prefix) == 8033 and c["suffix"] == 1970, "Wrong boundary")
    require(c["prefix_steps"] == 504 and c["suffix_steps"] == 124, "Step count")
    require(
        sorted(prefix, key=lambda i: sha(f"continuation/{seed}/{i}".encode()))[:32]
        == c["continuation"],
        "Future batch",
    )
    require(all(type(i) is int and 0 <= i < 3080 for i in c["overlap_ids"]), "Bad overlap")
    require(set(c["overlap_norm"]) <= set(c["overlap_ids"]), "Token overlap")
    require(
        c["tokens"] == "4282aea67ce81903a354a0ee1075bbc8a86409041306b989d449efe566b9c8e3",
        "WordPiece",
    )
    require(
        c["overlap_ids"] == [554, 976, 977, 1158, 1432, 1474, 2149, 2211, 2298, 3070],
        "Token matches",
    )
    raw = (REPORTS / "lengths.json").read_bytes()
    require(
        sha(raw) == "d6577b1dceb03d565f8cea0a1b83a761086b0c9b50bddbce4c6eeee235fc40cc",
        "Word lengths",
    )
    lengths = json.loads(raw)
    require(len(lengths) == 13083 and c["max_tokens"] == max(lengths) == 98, "Truncation")
    # Rebuild all minibatches in a distinct pass. Repeated lengths keep the shuffled tie order.
    removed = set(c["excluded"])
    suffix = [j for b in buckets for j in b[: len(b) // 5]]
    keep = []
    for offset, block in enumerate((prefix, suffix)):
        for rep in range(2):
            rng = random.Random((seed + offset) * 10 + rep)
            ids = block[:]
            rng.shuffle(ids)
            groups = {}
            for index in ids:
                groups.setdefault(lengths[index], []).append(index)
            ordered = [i for n in sorted(groups) for i in groups[n]]
            blocks = [ordered[i : i + 32] for i in range(0, len(ordered), 32)]
            rng.shuffle(blocks)
            for batch in blocks:
                keep.append([j for j in batch if j not in removed])
    require(
        len(keep) == 628 and all(keep) and canonical(keep) == c["schedule"], "Training schedule"
    )
    require(
        Counter(j for batch in keep for j in batch)
        == dict.fromkeys(set(range(10003)) - removed, 2),
        "Exposures",
    )


def metrics(y, pred, omit=()):
    require(
        len(pred) == len(y) and all(type(t) is int and t in LABELS for t in pred), "Predictions"
    )
    confusion = Counter(
        (v, p) for i, (v, p) in enumerate(zip(y, pred, strict=True)) if i not in omit
    )
    n = sum(confusion.values())
    tp = [confusion[i, i] for i in LABELS]
    support = [sum(confusion[i, j] for j in LABELS) for i in LABELS]
    predicted = [sum(confusion[j, i] for j in LABELS) for i in LABELS]
    require(min(support) > 0, "Class missing")
    macro = sum(2 * tp[i] / (support[i] + predicted[i]) for i in LABELS) / 77
    return dict(
        n=n,
        correct=sum(tp),
        accuracy=round(sum(tp) / n, 8),
        macro_f1=round(macro, 8),
        per_label_correct=tp,
        errors=sorted([a, b, n] for (a, b), n in confusion.items() if a != b),
    )


def pair(a, b, src, seed):
    require(a["arm"] == "repair" and b["arm"] == "refit" and a["seed"] == b["seed"] == seed, "Arms")
    c = a["common"]
    require(c == b["common"], "Data or schedule mismatch")
    validate(c, seed, src)
    for r in (a, b):
        for key, steps, count in [("prefix_cost", 504, 16066), ("fit", 124, 3786)]:
            obs = r[key]
            require(
                obs["steps"] == steps and obs["exposures"] == count and 0 < obs["seconds"] < 1e5,
                "Work counts",
            )
        for state in [r["coverage"], r["base_coverage"]] if r is a else [r["coverage"]]:
            require(
                state["layers"] == 12
                and state["tensors"] == 201
                and 10**8 < state["changed"] <= 109541453,
                "Coverage",
            )
        for obs in (
            ["now", "next", "original", "stale_now", "stale_next"] if r is a else ["now", "next"]
        ):
            v = r[obs]
            for field in ("logits", "weights", "optimizer"):
                require(len(bytes.fromhex(v[field])) == 32, "Digest length")
            require(
                metrics(c["labels"], v["pred"])["correct"] == v["correct"], "Misreported accuracy"
            )
    require(a["old_cost"]["steps"] == 124 and a["old_cost"]["exposures"] == 3940, "Old model")
    require(a["original"]["weights"] != a["now"]["weights"], "Unchanged weights")
    for key in ("weights", "logits", "pred"):
        require(a["now"][key] == a["stale_now"][key], "Broken negative control")
    require(a["now"]["optimizer"] != a["stale_now"]["optimizer"], "Stale moments missing")
    require(math.isfinite(a["stale_gap"]) and a["stale_gap"] >= 0, "Invalid gap")

    def different(v, w):
        return sum(i != j for i, j in zip(v["pred"], w["pred"], strict=True))

    exclude = set(c["overlap_ids"]) | set(c["overlap_norm"])
    out = dict(
        seed=seed,
        checkpoint=a["checkpoint"] == b["checkpoint"],
        now=a["now"] == b["now"],
        after=a["next"] == b["next"],
        different=different(a["now"], b["now"]),
        different_next=different(a["next"], b["next"]),
        old_changes=different(a["now"], a["original"]),
        stale_changes=different(a["next"], a["stale_next"]),
        stale_gap=a["stale_gap"],
        total_s=round(b["prefix_cost"]["seconds"] + b["fit"]["seconds"], 5),
        replay_s=a["fit"]["seconds"],
    )
    for name, v in [
        ("before", a["original"]),
        ("repair", a["now"]),
        ("refit", b["now"]),
        ("resumed", a["next"]),
    ]:
        out[name] = metrics(c["labels"], v["pred"])
        out[name + "_clean_test"] = metrics(c["labels"], v["pred"], exclude)
    return out


def main(folder):
    def read(name):
        return json.loads((folder / (name + ".json")).read_bytes(), object_pairs_hook=unique)

    src = read("source")
    if (folder / "audit.json").exists():
        manifest = read("audit")
        names = {f"{arm}-{i}" for arm in ("repair", "refit") for i in SEEDS}
        require(set(manifest["files"]) == names, "Missing run")
        for name, details in manifest["files"].items():
            require(
                details["file"] == sha((folder / (name + ".json")).read_bytes()),
                "Changed archive report",
            )
    return [pair(read(f"repair-{i}"), read(f"refit-{i}"), src, i) for i in SEEDS]


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--directory", type=Path, default=REPORTS)
    p.add_argument("--csv", type=Path)
    p.add_argument("--write", action="store_true")
    p.add_argument("--brief", action="store_true")
    args = p.parse_args()
    if args.csv:
        src = source(args.csv)
        path = args.directory / "source.json"
        if path.exists():
            require(src == json.loads(path.read_bytes()), "CSV mismatch")
        else:
            with path.open("x") as f:
                json.dump(src, f, separators=(",", ":"))
                f.write("\n")
    rows = main(args.directory)
    target = args.directory / "summary.json"
    if args.write:
        with target.open("x") as f:
            json.dump(rows, f, separators=(",", ":"))
            f.write("\n")
    require(rows == json.loads(target.read_bytes(), object_pairs_hook=unique), "Changed results")
    if args.brief:
        print("BERT. 77 тем, 10 003 обучающих текстов, 3 080 тестовых.")
        for r in rows:
            ok = r["checkpoint"] and r["now"] and r["after"]
            print(
                "Запуск",
                r["seed"],
                "• верных ответов",
                r["repair"]["correct"],
                "•",
                "эталон совпал" if ok else "обнаружено расхождение",
            )
        print("Проверены сохранённые отчёты. Повторного обучения не было.")
    for r in [] if args.brief else rows:
        print({k: v for k, v in r.items() if not isinstance(v, dict)})
        print(
            [
                (k, r[k]["n"], r[k]["accuracy"], r[k]["macro_f1"])
                for k in ("before", "repair", "refit", "repair_clean_test", "resumed")
            ]
        )
