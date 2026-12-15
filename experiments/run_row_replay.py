"""Repeat the declared two-corpus work comparison and bitwise continuation checks."""

import argparse
import json
from hashlib import sha256
from pathlib import Path
from statistics import median

from erasemap.basket import DATA, FORMAT, global_clock_counterexample, load, run_basket
from erasemap.row_replay import layout, plan

ROOT = Path(__file__).resolve().parents[1] / "benchmark"
PLAN = "4b75bcb6d5b74babcbe4508031c2b792c38655cedde80277d522376be132351c"


def study(source):
    data = load(source)
    ledger = {}
    for stride in (1, 4, 0):
        cache = layout(data.train, stride)
        totals = []
        for owner in sorted(set(data.owners)):
            removed = data.remove(owner)
            p = plan(data.train, removed, cache)
            suffix = len(data.train) - len(removed) - min(removed)
            if stride == 1 and (p.replay != p.affected or len(p.replay) > suffix):
                raise AssertionError("Invalid full-cache work")
            totals.append((len(p.replay), suffix, len(data.train) - len(removed), len(p.reads)))
        steps, suffix, cold, reads = zip(*totals, strict=True)
        ledger[str(stride)] = dict(
            owners=len(steps),
            replay=sum(steps),
            suffix=sum(suffix),
            scratch=sum(cold),
            median=median(steps),
            maximum=max(steps),
            beater=sum(x < y for x, y in zip(steps, suffix, strict=True)),
            max_delta=max(x - y for x, y in zip(steps, suffix, strict=True)),
            read=sum(reads),
            payload_bytes=len(cache) * FORMAT.size,
            trace=sha256(json.dumps(totals).encode()).hexdigest(),
        )
        print(source, stride, ledger[str(stride)], flush=True)
    checks = []
    for owner in data.examples():
        report = run_basket(source, owner)
        for stride in (0, 4):
            second = run_basket(source, owner, stride)
            if (second["reference"], second["after"]) != (report["restored"], report["after"]):
                raise ValueError("Mismatch by stride")
        checks.append({k: v for k, v in report.items() if k != "history"})
    main = ledger["1"]
    return dict(work=ledger, checks=checks, primary=4 * main["replay"] <= 3 * main["suffix"])


def run():
    if sha256((ROOT / "row-replay-v1.txt").read_bytes()).hexdigest() != PLAN:
        raise ValueError("Changed study design")
    if not global_clock_counterexample():
        raise ValueError("Missing counterexample")
    return dict(
        protocol=PLAN,
        source=DATA,
        global_clock_failed=True,
        results={k: study(k) for k in sorted(DATA)},
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--output", type=Path)
    group.add_argument("--check", type=Path)
    args = parser.parse_args()
    result = run()
    if args.output:
        with args.output.open("x", encoding="utf-8") as f:
            json.dump(result, f, sort_keys=True, indent=2)
            f.write("\n")
    elif result != json.loads(args.check.read_bytes()):
        raise SystemExit("Result does not match")
    print("Verified event counts, states and continuation.")
