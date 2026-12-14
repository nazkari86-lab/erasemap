"""Reconstruct collisions by direct transcript replay, independently of bit masks."""

from __future__ import annotations

import argparse
import json
from itertools import combinations
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from erasemap.adaptive_labels import Router
from erasemap.label_shadow import shadow_plan
from erasemap.proof_bundle import commitment
from erasemap.step_marker import conflicts_for, optimize
from erasemap.step_witness import Scheduler, audit, context_for
from experiments.run_continuation import BASE, compare, read_json
from experiments.run_labels import read_gzip
from experiments.run_step_marker import BANK, MODES
from scripts.verify_marker_optimum import optimum


def enumerate_ids(plan, candidate, budget):
    """Return possible continuations and the number of distinct error patterns before stopping."""

    def simulate(k, value):
        taken = []
        order = plan.prefix
        errors = [0] * plan.n
        active = list(range(plan.n))
        for step in range(min(budget, plan.width)):
            if step == len(plan.prefix):
                order = plan.route(taken)
            j = order[step]
            y = value if step == k else candidate[j]
            taken.append(y)
            for i in active:
                errors[i] += plan.clean[i][j] != y
            active = [i for i in active if errors[i] <= plan.t]
            if not active:
                break
        return taken, active

    ys, first = simulate(-1, -1)
    seen = set(first)
    trials = 1
    if plan.t:
        for k, y in enumerate(ys):
            for z in range(plan.classes):
                if y != z:
                    seen.update(simulate(k, z)[1])
                    trials += 1
    return tuple(sorted(seen)), trials


def enumerate_balanced(conflicts):
    best = -1
    ties = 0
    first = None
    total = 0
    for cols in combinations(range(1, 16), 8):
        bits = "".join("1" if k in cols else "0" for k in range(16))
        v = sum(all(bits[i] != bits[j] for j in js) for i, js in conflicts)
        if v > best:
            best, first, ties = v, bits, 1
        elif v == best:
            first = min(first, bits)
            ties += 1
        total += v
    return dict(proxy_score=best, code=first, ties=ties), total


def replay():
    bank = read_gzip(BANK)["cases"]
    rows = read_json(BASE / "results/step-marker-v1.json")["cases"]
    trials = arms = balanced = unconstrained = signed = 0
    counts = {
        k: {"witness": 0, "worst": 0, "clean": 0, "envelope_min": 99999, "envelope_max": 0}
        for k in MODES
    }
    key = Ed25519PrivateKey.generate()
    for r, expected in zip(bank, rows, strict=True):
        clean, shadows = r["clean"], r["shadows"]
        orders = shadow_plan(clean, shadows)
        for mode, (t, b) in MODES.items():
            plan = Router(clean, shadows, 10, orders["shadow3" if t else "shadow"][:2], t)
            table = expected[mode]
            results = table["both"]
            actual = conflicts_for(plan, r["both"], b)
            if r["block"] == 0:
                proxy = conflicts_for(plan, shadows, b)
                ref, _ = enumerate_balanced(proxy)
                compare(ref, {k: table[k] for k in ref})
                _, avg = enumerate_balanced(actual)
                compare(avg, results["random_sum"])
                balanced += 1
                if mode == "one8":
                    best = optimize(16, proxy)
                    compare(
                        optimum(16, proxy),
                        dict(bits=list(best.bits), score=best.score, ties=best.ties),
                    )
                    unconstrained += 1
            c = counts[mode]
            for (i, ids), row in zip(actual, r["both"], strict=True):
                true, n = enumerate_ids(plan, row, b)
                compare(list(ids), list(true))
                compare(
                    all(table["code"][j] != table["code"][i] for j in true),
                    results["marker"][i] == "1",
                )
                compare(i not in true, results["full"][i] == "1")
                c["worst"] += i not in true
                trials += n
                arms += 1
                for kind, obs in (("clean", clean[i]), ("witness", row)):
                    context = context_for(
                        plan,
                        f"speech-{r['seed']}-{r['block']}-{kind}-{i}",
                        commitment((mode, r["seed"], r["block"])),
                        b,
                    )
                    journal = Scheduler(key, context, 16, i)
                    receipt = audit(
                        plan, obs.__getitem__, b, context, key.public_key(), journal.answer
                    )
                    if receipt["status"] == "UNVERIFIED":
                        raise ValueError("Signature")
                    mismatch = sum(clean[i][z["point"]] != z["label"] for z in receipt["trace"]) > t
                    compare(mismatch, receipt["status"] == "INCONSISTENT")
                    if mismatch and kind == "clean":
                        raise ValueError("Wrong clean verdict")
                    c[kind] += mismatch
                    c["envelope_min"] = min(c["envelope_min"], receipt["request_bytes"])
                    c["envelope_max"] = max(c["envelope_max"], receipt["request_bytes"])
                    signed += 1
    compare([len(bank), arms, balanced, unconstrained, signed], [64, 3072, 12, 4, 6144])
    return dict(
        transcripts=trials,
        arms=arms,
        signed=signed,
        balanced=balanced,
        unrestricted=unconstrained,
        modes=counts,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--output", type=Path)
    g.add_argument("--check", type=Path)
    args = p.parse_args()
    result = replay()
    if args.output:
        with args.output.open("x") as f:
            json.dump(result, f, indent=2)
            f.write("\n")
    else:
        compare(read_json(args.check), result)
    print(result)
