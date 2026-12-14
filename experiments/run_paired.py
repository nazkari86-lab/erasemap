"""Locked FSDD comparison. No training, downloads or external services."""

import argparse
import gzip
import json
from hashlib import sha256
from pathlib import Path

from erasemap.adaptive_labels import Router
from erasemap.label_design import choose
from erasemap.label_shadow import shadow_plan
from erasemap.paired_probes import Paired, coverable, rank
from erasemap.step_marker import conflicts_for
from experiments.run_continuation import BASE, compare, read_json
from experiments.run_labels import read_gzip
from scripts.verify_consensus_tree import optimum

BANK = BASE / "results/speaker-torch-v1.json.gz"
PROTOCOL = "157c3e315f4d90fe683491a83e83a073ee2ce90588d2f61078dac4444d20b3c1"
SEEDS = (17, 83, 109, 223, 421, 653, 787, 1103)
METHODS = ("previous", "expanded", "fixed", "greedy", "matched", "paired", "raw")


def direct(plan, row, index, b):
    """Independently branch on every alternative response before stopping."""

    def simulate(k, v):
        asked = []
        replies = []

        def ask(j):
            if j in asked or len(asked) >= b:
                raise ValueError("Input reused or over budget")
            y = v if len(asked) == k else row[j]
            asked.append(j)
            replies.append(y)
            return y

        plan.run(ask, b)
        return replies, sum(
            plan.clean[index][j] != y for j, y in zip(asked, replies, strict=True)
        ) > 1

    actual, result = simulate(-1, -1)
    trials = 1
    for k, x in enumerate(actual):
        for y in range(plan.classes):
            if x != y:
                result &= simulate(k, y)[1]
                trials += 1
    return result, trials


def bits(values):
    return "".join("1" if v else "0" for v in values)


def drift(rows):
    return sum(len(set(r[i : i + 3])) > 1 for r in rows for i in range(0, len(r), 3))


def policies(c, s):
    original = [r[::3] for r in c]
    proxies = [r[::3] for r in s]
    order = rank(c, s)
    expanded = shadow_plan(c, s)
    matched = [
        sum(1 << i for i, y in enumerate(col[len(c) :]) if y != col[i % len(c)])
        for col in zip(*c, *s, strict=True)
    ]
    return (
        Router(original, proxies, 10, shadow_plan(original, proxies)["shadow3"][:2], 1),
        Router(c, s, 10, expanded["shadow3"][:2], 1),
        Paired(c, s, 10, order),
        dict(
            fixed=[3 * j + d for j in order for d in range(3)],
            greedy=expanded["shadow3"],
            matched=choose(matched, 16, 3)[0],
        ),
    )


def measure(r, kind):
    clean, proxies, actual = (r[k][kind] for k in ("clean", "shadows", "both"))
    if len(clean) != 16 or len(proxies) != 48 or len(actual) != 16 or r["centers"] < 16:
        raise ValueError("Incomplete experiment")
    if any(len(z) != r["centers"] * 3 for z in clean + proxies + actual):
        raise ValueError("Unexpected bank width")
    prev, large, paired, orders = policies(clean, proxies)
    centers = [z[::3] for z in actual]
    result = dict(
        nonconstant=[drift(clean), drift(actual)],
        groups=len(clean) * r["centers"],
        order=list(paired.order),
    )
    for b in (4, 8, 16) if kind == "near" else (8,):
        primary = b == 8 and kind == "near"
        vals = {}
        enumerated = 0
        for name, plan, rows in [
            ("previous", prev, centers),
            ("expanded", large, actual),
            ("paired", paired, actual),
        ]:
            if name == "paired":
                paths = [paired.worst_case(row, b) for row in rows]
                hits = [not (mask & (1 << i)) for i, (mask, _) in enumerate(paths)]
                vals["without"] = bits(not mask for mask, _ in paths)
            else:
                hits = [i not in ids for i, ids in conflicts_for(plan, rows, b)]
            vals[name] = bits(hits)
            if primary:
                for i, row in enumerate(rows):
                    detected, n = direct(plan, row, i, b)
                    compare(detected, hits[i])
                    enumerated += n
        for name, ids in orders.items():
            if len(set(ids[:b])) != b:
                raise ValueError("Budget")
            vals[name] = bits(
                sum(x[j] != y[j] for j in ids[:b]) >= 3 for x, y in zip(clean, actual, strict=True)
            )
        vals["raw"] = bits(
            sum(x[j] != y[j] for j in range(b)) >= 3
            for x, y in zip(r["clean"]["raw"], r["both"]["raw"], strict=True)
        )
        vals["ceiling"] = bits(
            sum(a != v for a, v in zip(x, y, strict=True)) >= 3
            for x, y in zip(clean, actual, strict=True)
        )
        if any(h == "1" and c == "0" for h, c in zip(vals["paired"], vals["ceiling"], strict=True)):
            raise ValueError("Exceeded bank bound")
        traces = [paired.run(row.__getitem__, b)["trace"] for row in actual]
        vals["observed"] = bits(
            sum(z["label"] != clean[i][z["point"]] for z in trace) > 1
            for i, trace in enumerate(traces)
        )
        vals["calls"] = sum(map(len, traces))
        vals["verified"] = enumerated
        vals["clean_rejected"] = 0
        if primary:
            for field in ("first", "second", "clock"):
                vals[field] = bits(
                    not (paired.worst_case(row, b)[0] & (1 << i)) for i, row in enumerate(r[field])
                )
            vals["outside"] = sum(not paired.worst_case(row, b)[0] for row in r["outside"])
        trials = 0
        for row in clean:
            # A union containing the clean ID alone would not certify every history.
            y = paired.run(row.__getitem__, b)
            for k in range(-1, y["calls"]):
                for v in range(10) if k >= 0 else (-1,):
                    if k >= 0 and v == y["trace"][k]["label"]:
                        continue

                    def query(j, v=v, k=k, row=row, y=y):
                        return v if k >= 0 and j == y["trace"][k]["point"] else row[j]

                    trial = paired.run(query, b)
                    if (
                        trial["detected"]
                        or sum(row[z["point"]] != z["label"] for z in trial["trace"]) > 1
                    ):
                        vals["clean_rejected"] += 1
                    trials += 1
        vals["verified_clean"] = trials
        compare(0, vals["clean_rejected"])
        result[str(b)] = vals
    return result


def run(bank):
    compare(PROTOCOL, sha256((BASE / "paired-v1.txt").read_bytes()).hexdigest())
    packet = read_gzip(bank)
    compare(sha256((BASE / "fsdd-v1.0.10.zip").read_bytes()).hexdigest(), packet["data"])
    compare("2.12.0", packet["torch"])
    small = 0
    for n in range(1, 5):
        for b in range(3 * n + 1):
            compare(optimum(n, b), coverable(n, b))
            small += 1
    rows = []
    expected = [(s, i) for s in SEEDS for i in range(6)]
    for (s, i), r in zip(expected, packet["cases"], strict=True):
        compare([s, i, 450, [215, 180]], [r["seed"], r["speaker"], r["removed"], r["steps"]])
        rows.append(
            dict(
                seed=s,
                speaker=i,
                correct=r["correct"],
                near=measure(r, "near"),
                far=measure(r, "far"),
            )
        )
    sums = {}
    for kind in ("near", "far"):
        current = [r[kind] for r in rows]
        out = {
            "groups": sum(r["groups"] for r in current),
            "nonconstant": [sum(r["nonconstant"][i] for r in current) for i in (0, 1)],
        }
        for b in ("4", "8", "16") if kind == "near" else ("8",):
            group = [r[b] for r in current]
            out[b] = {
                k: sum(r[k].count("1") if isinstance(v, str) else r[k] for r in group)
                for k, v in group[0].items()
            }
        sums[kind] = out
    main = sums["near"]["8"]
    person = [
        {k: sum(r["near"]["8"][k].count("1") for r in rows if r["speaker"] == i) for k in METHODS}
        for i in range(6)
    ]
    diffs = {}
    for name in METHODS:
        pairs = [(r["near"]["8"]["paired"], r["near"]["8"][name]) for r in rows]
        diffs[name] = dict(
            wins=sum(x > y for a, d in pairs for x, y in zip(a, d, strict=True)),
            losses=sum(x < y for a, d in pairs for x, y in zip(a, d, strict=True)),
            better=sum(a.count("1") > d.count("1") for a, d in pairs),
            worse=sum(a.count("1") < d.count("1") for a, d in pairs),
        )
    return dict(
        protocol=PROTOCOL,
        bank=sha256(gzip.decompress(bank.read_bytes())).hexdigest(),
        exact_checks=small,
        correct=sum(r["correct"] for r in rows),
        tested=7200,
        arms=768,
        success=main["paired"] > max(main[k] for k in METHODS[:5]) and main["clean_rejected"] == 0,
        totals=sums,
        person=person,
        diffs=diffs,
        cases=rows,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bank", type=Path, default=BANK)
    g = parser.add_mutually_exclusive_group(required=True)
    g.add_argument("--check", type=Path)
    g.add_argument("--output", type=Path)
    a = parser.parse_args()
    result = run(a.bank)
    if a.check:
        compare(read_json(a.check), result)
    else:
        with a.output.open("x") as f:
            json.dump(result, f, separators=(",", ":"))
            f.write("\n")
    print(
        "6 дикторов, 48 условий, 768 продолжений. Проверок на малых задачах", result["exact_checks"]
    )
    for b in ("4", "8", "16"):
        t = result["totals"]["near"][b]
        print(
            "До",
            b,
            "ответов. Прежний порядок",
            t["previous"],
            "фиксированные тройки",
            t["fixed"],
            "пары",
            t["paired"],
        )
    print("Основная гипотеза", "подтвердилась" if result["success"] else "не подтвердилась")


if __name__ == "__main__":
    main()
