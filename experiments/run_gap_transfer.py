"""Post-FSDD test of probe allocation across two states, on another corpus."""

import argparse
import gzip
import json
from hashlib import sha256
from pathlib import Path

from erasemap.gap_audit import design, joint
from erasemap.gap_replay import (
    ARMS,
    DIGIT_BANK,
    DIGIT_DATA,
    DIGIT_HASH,
    DIGIT_LOCK,
    DIGIT_SEEDS,
    dataset,
)
from experiments.run_continuation import BASE, compare, read_json
from experiments.run_gap import measure
from experiments.run_labels import read_gzip

ALL = (*ARMS, "joint")


def extend(row, methods):
    bank = joint(row)
    result = measure(
        {**row, "joint": bank, "speaker": row.get("block", row.get("speaker"))}, methods
    )
    if "block" in row:
        result["block"] = result.pop("speaker")
    plan, _ = design(bank["clean"], bank["shadows"])
    width = len(row["passive"]["clean"][0])
    split = []
    for x in bank["stale"]:
        trial = plan.run(x.__getitem__, 8)
        n = sum(item["point"] < width for item in trial["trace"])
        split.append([n, trial["calls"] - n])
    result["split"] = split
    return result


def score(rows, arms):
    totals = {}
    for b in ("4", "8", "16"):
        table = {}
        for a in arms:
            group = [r[a][b] for r in rows]
            table[a] = {
                k: sum(v[k].count("1") if isinstance(v[k], str) else v[k] for v in group)
                for k in group[0]
                if k != "sizes"
            }
        totals[b] = table
    main = totals["8"]["joint"]
    for i, key in enumerate(("before", "after")):
        main[key] = sum(x[i] for r in rows for x in r["split"])
    compare(main["stale_calls"], main["before"] + main["after"])
    main["both"] = sum(min(x) > 0 for r in rows for x in r["split"])
    if "ordinary" in arms:
        for arm in ("ordinary", "joint"):
            other = "joint" if arm == "ordinary" else "ordinary"
            totals["8"][arm]["unique"] = sum(
                x > z
                for r in rows
                for x, z in zip(r[arm]["8"]["adaptive"], r[other]["8"]["adaptive"], strict=True)
            )
    return totals


def run(bank):
    compare(DIGIT_LOCK, sha256((BASE / "gap-transfer-v1.txt").read_bytes()).hexdigest())
    compare(DIGIT_DATA, sha256((BASE / "optdigits.zip").read_bytes()).hexdigest())
    compare(DIGIT_HASH, sha256(gzip.decompress(bank.read_bytes())).hexdigest())
    packet = read_gzip(bank)
    compare(
        [DIGIT_LOCK, DIGIT_DATA, "2.12.0"], [packet["protocol"], packet["data"], packet["torch"]]
    )
    group = []
    for key, r in zip(
        [[s, i, j] for s in DIGIT_SEEDS for i in range(8) for j in range(8)],
        packet["cases"],
        strict=True,
    ):
        compare(key, [r["seed"], r["block"], r["first"]])
        group.append(extend(r, ALL))
    totals = score(group, ALL)
    top = totals["8"]
    best = max(
        top[a][m] for a in ALL for m in ("fixed", "adaptive") if (a, m) != ("joint", "adaptive")
    )
    print("OptDigits", top["joint"]["adaptive"], "лучшее сравнение", best, flush=True)
    extras = [extend(r, ("joint",)) for r in dataset()]
    return dict(
        protocol=DIGIT_LOCK,
        bank=DIGIT_HASH,
        test=32 * 1697,
        arms=2048,
        correct=sum(r["correct"] for r in group[::8]),
        cases=group,
        totals=totals,
        exploratory=score(extras, ("joint",)),
        success=top["joint"]["adaptive"] > best
        and all(not a["rejected_clean_paths"] for a in top.values()),
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--bank", type=Path, default=DIGIT_BANK)
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--output", type=Path)
    group.add_argument("--check", type=Path)
    args = p.parse_args()
    result = run(args.bank)
    if args.check:
        compare(read_json(args.check), result)
    else:
        with args.output.open("x") as f:
            json.dump(result, f, separators=(",", ":"))
            f.write("\n")
    print("Гипотеза переноса", "подтвердилась" if result["success"] else "не подтвердилась")


if __name__ == "__main__":
    main()
