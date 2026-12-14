"""Replay partially logged training and cross-check shortest witnesses offline."""

import argparse
import gzip
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path

from erasemap.gap_audit import assess, design
from erasemap.gap_replay import ARMS, BANK, CORPUS, HASH, LOCK, SEEDS
from erasemap.step_marker import conflicts_for
from experiments.run_continuation import BASE, compare, read_json
from experiments.run_labels import read_gzip
from scripts.verify_gap_witness import minimum


def exhaustive(plan, row, b):
    """Enumerate every reachable transcript, including corrupted routing replies."""

    def replay(k, label):
        points = []
        answers = []

        def ask(j):
            if j in points or len(points) >= b:
                raise ValueError("Probe reused or over budget")
            value = label if len(points) == k else row[j]
            points.append(j)
            answers.append(value)
            return value

        out = plan.run(ask, b)
        matrix = [[r[j] for j in points] for r in plan.clean]
        ids = {
            i
            for i, path in enumerate(matrix)
            if sum(u != v for u, v in zip(path, answers, strict=True)) <= 1
        }
        compare(not ids, out["detected"])
        return answers, matrix, ids

    observed, matrix, ids = replay(-1, -1)
    verdict = assess(observed, matrix, 1, complete=True)
    compare(sorted(ids), verdict.possible)
    compare(minimum(observed, matrix, 1), verdict.witness)
    reachable = ids.copy()
    common = ids.copy()
    for j, x in enumerate(observed):
        for y in range(10):
            if x != y:
                keep = replay(j, y)[2]
                reachable.update(keep)
                common.intersection_update(keep)
    return dict(
        reachable=tuple(sorted(reachable)),
        common=common,
        observed=ids,
        trials=1 + 9 * len(observed),
        calls=len(observed),
        witness=len(verdict.witness or []),
    )


def bits(values):
    return "".join("1" if x else "0" for x in values)


def fixed(c, d):
    return [[sum(u != v for u, v in zip(x, y, strict=True)) for y in c] for x in d]


def measure(row, arms=ARMS):
    out = {k: row[k] for k in ("speaker", "seed", "first", "correct")}
    nominal = (row["first"] + 1) % 8
    plans = {}
    for arm in arms:
        bank = row[arm]
        c, s, f = (bank[k] for k in ("clean", "shadows", "stale"))
        plan, order = design(c, s)
        if len(f) != 8 or plan.width % 3:
            raise ValueError("Unexpected bank shape")
        plans[arm] = (bank, order)
        details = dict(width=plan.width)
        for b in (4, 8, 16):
            conflicts = conflicts_for(plan, f, b)
            clean = conflicts_for(plan, c, b)
            # Sanity check on unperturbed paths. Full enumeration follows for b=8.
            for row_i, x in enumerate(c):
                key = tuple(x[j] for j in plan.prefix)
                if len(set(plan.route(key)[:b])) != b:
                    raise ValueError("Repeated input")
                if row_i not in clean[row_i][1]:
                    raise ValueError("Clean path omitted")
            vals = dict(
                adaptive=bits(not ids for _, ids in conflicts),
                known=bits(i not in ids for i, ids in conflicts),
                fixed=bits(all(sum(x[j] != y[j] for j in order[:b]) >= 3 for y in c) for x in f),
                nominal_guaranteed=bits(nominal not in ids for _, ids in clean),
            )
            if b == 8:
                for name, rows, expected in (("clean", c, clean), ("stale", f, conflicts)):
                    checked = [exhaustive(plan, x, b) for x in rows]
                    for (i, ids), z in zip(expected, checked, strict=True):
                        compare(ids, z["reachable"])
                        if name == "clean" and i not in z["common"]:
                            raise ValueError("Rejected a possible clean path")
                    vals[name + "_trials"] = sum(z["trials"] for z in checked)
                    vals[name + "_calls"] = sum(z["calls"] for z in checked)
                    if name == "clean":
                        vals["rejected_clean_paths"] = sum(not z["common"] for z in checked)
                        vals["nominal_actual"] = bits(nominal not in z["observed"] for z in checked)
                        vals["nominal_possible"] = bits(nominal not in z["common"] for z in checked)
                    else:
                        vals["observed"] = bits(not z["observed"] for z in checked)
                        vals["sizes"] = [z["witness"] for z in checked]
            details[str(b)] = vals
        out[arm] = details
    if arms != ARMS:
        return out
    linked = {}
    for b in (4, 8, 16):

        def halves(arm, b=b):
            bank, order = plans[arm]
            return fixed(
                *[
                    [[r[j] for j in order[: b // 2]] for r in bank[key]]
                    for key in ("clean", "stale")
                ]
            )

        before = halves("passive")
        after = halves("coast")
        pairs = list(zip(before, after, strict=True))
        linked[str(b)] = dict(
            same=bits(min(a + b for a, b in zip(x, y, strict=True)) >= 3 for x, y in pairs),
            separate=bits(min(x) + min(y) >= 3 for x, y in pairs),
        )
    out["linked"] = linked
    return out


def summarize(rows):
    def hits(arm, b, method):
        return "".join(r[arm][str(b)][method] for r in rows)

    out = {}
    for b in (4, 8, 16):
        totals = {}
        for arm in (*ARMS, "linked"):
            totals[arm] = {
                k: (
                    hits(arm, b, k).count("1")
                    if isinstance(v, str)
                    else sum(r[arm][str(b)][k] for r in rows)
                )
                for k, v in rows[0][arm][str(b)].items()
                if k != "sizes"
            }
            if b == 8 and arm != "linked":
                sizes = Counter(str(n) for r in rows for n in r[arm]["8"]["sizes"] if n)
                totals[arm]["sizes"] = dict(sorted(sizes.items()))
        out[str(b)] = totals
    for arm in ("passive", "ordinary"):
        pairs = list(zip(hits("coast", 8, "adaptive"), hits(arm, 8, "adaptive"), strict=True))
        out["8"][arm]["only_coast"] = sum(x > y for x, y in pairs)
        out["8"][arm]["only_other"] = sum(x < y for x, y in pairs)
    return out


def run(bank):
    compare(LOCK, sha256((BASE / "gap-v1.txt").read_bytes()).hexdigest())
    compare(CORPUS, sha256((BASE / "fsdd-v1.0.10.zip").read_bytes()).hexdigest())
    compare(HASH, sha256(gzip.decompress(bank.read_bytes())).hexdigest())
    data = read_gzip(bank)
    compare([LOCK, CORPUS, "2.12.0"], [data["protocol"], data["data"], data["torch"]])
    expected = [[s, i, j] for s in SEEDS for i in range(6) for j in range(8)]
    rows = []
    for key, r in zip(expected, data["cases"], strict=True):
        compare(key, [r["seed"], r["speaker"], r["first"]])
        rows.append(measure(r))
    totals = summarize(rows)
    person = [
        {a: sum(r[a]["8"]["adaptive"].count("1") for r in rows if r["speaker"] == i) for a in ARMS}
        for i in range(6)
    ]
    main = totals["8"]
    return dict(
        protocol=LOCK,
        bank=HASH,
        arms=1536,
        accuracy_count=sum(r["correct"] for r in rows[::8]),
        test=3600,
        person=person,
        totals=totals,
        cases=rows,
        false_alarms=sum(main[a]["rejected_clean_paths"] for a in ARMS),
        success=main["coast"]["adaptive"]
        > max(main[a]["adaptive"] for a in ("passive", "ordinary")),
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--bank", type=Path, default=BANK)
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", type=Path)
    group.add_argument("--output", type=Path)
    args = p.parse_args()
    result = run(args.bank)
    if args.check:
        compare(read_json(args.check), result)
    else:
        with args.output.open("x") as f:
            json.dump(result, f, separators=(",", ":"))
            f.write("\n")
    print("Вариантов на метод", result["arms"], "· допустимых замен на историю до 1")
    for b, arms in result["totals"].items():
        print(
            b,
            "· без шага, нулевой градиент, обычный шаг",
            *[arms[a]["adaptive"] for a in ARMS],
        )
    print("Основная гипотеза", "подтвердилась" if result["success"] else "не подтвердилась")


if __name__ == "__main__":
    main()
