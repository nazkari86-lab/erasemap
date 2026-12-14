"""Recompute the matched rounded-update study on the three installed fixtures."""

import argparse
import json
from hashlib import sha256
from pathlib import Path

from erasemap.fork_audit import DESIGNS, FAULTS, PRECISIONS, design, replies, rounded, score, states
from erasemap.pair_archive import DELETIONS
from erasemap.pair_data import public
from erasemap.proof_bundle import canonical_json

BASE = Path(__file__).resolve().parents[1] / "benchmark"
LOCK = "eae7cef5ed374a9e99c20c4aaa552798cfc128aeda60d5a211f14ad97687ffe3"


def study(name):
    source = public(name)
    d, k = len(source.test[0]) - 1, source.classes
    plans = {arm: design(d, k, arm) for arm in DESIGNS}
    result = {
        arm: dict(
            rows=p.blocks[0].count,
            energy=p.energy,
            copies=len(p.blocks),
            scores={
                m: dict(passed=0, count_errors=0, failed=0, maximum=None, wins=0, losses=0)
                for m in PRECISIONS
            },
        )
        for arm, p in plans.items()
    }
    decisions = {fault: dict.fromkeys(PRECISIONS, 0) for fault in FAULTS}
    trace = sha256()
    for drop in DELETIONS:
        checks = states(source, drop)
        clean = checks[0]
        base = {}
        for arm, p in plans.items():
            refs = replies(clean, p)
            wins = {}
            for m in PRECISIONS:
                view = rounded(refs, m)
                s = score(clean, view, p)
                row = result[arm]["scores"][m]
                wins[m] = s.passed
                row["passed"] += s.passed
                row["count_errors"] += not s.count_ok
                row["failed"] += s.error is None
                if s.error is not None:
                    row["maximum"] = max(row["maximum"] or 0, s.error)
                if arm != "C":
                    row["wins"] += s.passed and not base[m]
                    row["losses"] += base[m] and not s.passed
                trace.update(canonical_json([drop, arm, m, s.count_ok, s.error is None, s.passed]))
            if arm == "C":
                base = wins
            if arm == "D":
                for fault, test in zip(FAULTS, checks, strict=True):
                    other = replies(test, p)
                    if (test == clean) != (fault == "clean"):
                        raise ValueError("unexpected drift")
                    for m in PRECISIONS:
                        different = rounded(other, m) != rounded(refs, m)
                        decisions[fault][m] += different
                        trace.update(canonical_json([drop, fault, m, different]))
    for rec in result.values():
        for item in rec["scores"].values():
            if item["maximum"] is not None:
                item["maximum"] = float(format(item["maximum"], ".6g"))
    ok = result["D"]["scores"]["10"]["passed"] > result["C"]["scores"]["10"]["passed"]
    print(
        name,
        [(arm, [result[arm]["scores"][m]["passed"] for m in PRECISIONS]) for arm in DESIGNS],
        decisions,
        flush=True,
    )
    return dict(
        features=d,
        classes=k,
        trials=len(DELETIONS),
        methods=result,
        detected=decisions,
        primary=ok,
        decision_digest=trace.hexdigest(),
    )


def run():
    if sha256((BASE / "fork-v1.txt").read_bytes()).hexdigest() != LOCK:
        raise ValueError("protocol mismatch")
    return dict(protocol=LOCK, results={name: study(name) for name in ("mhealth", "har", "emg")})


def compare(a, b, names=("mhealth", "har", "emg")):
    for name in names:
        for arm in DESIGNS:
            for m in PRECISIONS:
                x, y = [
                    v["results"][name]["methods"][arm]["scores"][m].pop("maximum") for v in (a, b)
                ]
                if x != y and (x is None or y is None or abs(x - y) > max(1e-10, abs(x) * 1e-4)):
                    raise ValueError("error mismatch")
    if canonical_json(a) != canonical_json(b):
        raise ValueError("replay mismatch")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--output", type=Path)
    choice.add_argument("--check", type=Path)
    args = parser.parse_args()
    actual = run()
    if args.check:
        compare(actual, json.loads(args.check.read_bytes()))
        print("All fork decisions and error bounds agree.")
    else:
        with args.output.open("xb") as f:
            f.write(canonical_json(actual) + b"\n")
