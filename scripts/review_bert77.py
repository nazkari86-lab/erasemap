"""External reader for archived BERT predictions. Python -IS, no package imports."""

import argparse
import csv
import json
from collections import Counter
from pathlib import Path


def check(ok, label):
    if not ok:
        raise ValueError(label)


def unique(pairs):
    check(len(dict(pairs)) == len(pairs), "Duplicate field")
    return dict(pairs)


def review(folder):
    def load(path):
        return json.loads((folder / path).read_bytes(), object_pairs_hook=unique)

    src = load("source.json")
    train, labels = src["train_labels"], src["labels"]
    names = src["names"]
    check(len(names) == len(set(names)) == 77 and len(train) == 10003, "Data size")
    check(Counter(labels) == dict.fromkeys(range(77), 40), "Expected 40 tests per topic")
    rows = []
    for seed in (13, 37, 71):
        a = load(f"repair-{seed}.json")
        c = a["common"]
        drop = c["excluded"]
        check(c["labels"] == labels and c["names"] == names, "Alignment")
        check(all(type(i) is int and 0 <= i < len(train) for i in drop), "Train IDs")
        check([train[i] for i in drop] == list(range(77)), "Expected one deletion per topic")
        check(c["trainable"] == 109541453 and a["fit"]["steps"] == 124, "Scope")

        def validate(doc, arm, stages, seed=seed, c=c):
            check(doc["arm"] == arm and doc["seed"] == seed and doc["common"] == c, "Pair")
            for stage in stages:
                record = doc[stage]
                pred = record["pred"]
                check(all(type(i) is int and 0 <= i < 77 for i in pred), "Bad prediction")
                correct = sum(i == j for i, j in zip(labels, pred, strict=True))
                check(correct == record["correct"], "Wrong score")
                for key in ("weights", "optimizer", "logits"):
                    check(len(bytes.fromhex(record[key])) == 32, "Digest")

        validate(a, "repair", ("original", "now", "next", "stale_now", "stale_next"))
        check(a["now"]["pred"] == a["stale_now"]["pred"], "Stale control")
        check(a["now"]["optimizer"] != a["stale_now"]["optimizer"], "Missing control")
        for variant, prefix in [("original", ""), ("matched", "matched/"), ("flags", "flags/")]:
            if variant == "flags" and seed != 71:
                continue
            b = load(f"{prefix}refit-{seed}.json")
            validate(b, "refit", ("now", "next"))
            same = all(a[key] == b[key] for key in ("checkpoint", "now", "next"))
            for topic, name in enumerate(names):
                ids = [i for i, y in enumerate(labels) if y == topic]

                def different(x, y, ids=ids):
                    return sum(x["pred"][i] != y["pred"][i] for i in ids)

                rows.append(
                    dict(
                        seed=seed,
                        variant=variant,
                        topic=topic,
                        name=name,
                        excluded=drop[topic],
                        n=len(ids),
                        correct=sum(a["now"]["pred"][i] == topic for i in ids),
                        different=different(a["now"], b["now"]),
                        after=different(a["next"], b["next"]),
                        stale=different(a["next"], a["stale_next"]),
                        pair_equal=int(same),
                    )
                )
    check(len(rows) == 7 * 77, "Incomplete")
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    result = review(args.folder)
    with args.out.open("x", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(result[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(result)
    for k in range(0, len(result), 77):
        group = result[k : k + 77]
        print(
            group[0]["seed"],
            group[0]["variant"],
            {
                field: sum(row[field] for row in group)
                for field in ("n", "correct", "different", "after", "stale")
            },
            "pair_equal",
            group[0]["pair_equal"],
        )
