"""Apply the frozen designs to UCI 287 and test repaired model continuation."""

import argparse
import json
from hashlib import sha256
from pathlib import Path

from erasemap.cohort_head import fit
from erasemap.pair_archive import DELETIONS
from erasemap.pair_data import public
from erasemap.pair_replay import labels
from erasemap.proof_bundle import canonical_json
from experiments.run_forks import BASE, LOCK, compare, study

PLAN = "512be2e0abf78c14edfee1da631052f9809bab3b4f0fd450b921acb74fd4f1a2"


def continuation():
    data = public("chest")
    full = data.block(tuple(row for block in data.train for row in block))
    test = data.test
    truth = tuple(row[0] for row in test)
    result = []
    for drop in DELETIONS:
        keep = tuple(row for i, block in enumerate(data.train) if i not in drop for row in block)
        gone = tuple(row for i in drop for row in data.train[i])
        repaired = full.combine(data.block(gone), subtract=True)
        fresh = data.block(keep)
        extra = data.block(keep[:32])
        clean = data.block(keep + keep[:32])
        for a, b in ((repaired, fresh), (repaired.combine(extra), clean)):
            if a != b or fit(a) != fit(b):
                raise ValueError("repair mismatch")
        current = fit(fresh)
        before = labels(current.scores(test))
        pending = labels(fit(full.combine(extra)).scores(test))
        after = labels(fit(clean).scores(test))

        def different(a, b):
            return sum(x != y for x, y in zip(a, b, strict=True))

        result.append(
            dict(
                drop=[data.ids[i] for i in drop],
                correct=len(test) - different(before, truth),
                updated_correct=len(test) - different(after, truth),
                changed=different(pending, after),
            )
        )
    return dict(training=full.count, test=len(test), trials=result)


def run():
    for file, pin in (("fork-transfer-v1.txt", PLAN), ("fork-v1.txt", LOCK)):
        if sha256((BASE / file).read_bytes()).hexdigest() != pin:
            raise ValueError("Unexpected study plan")
    return dict(
        protocol=PLAN, source=LOCK, results={"chest": study("chest")}, resume=continuation()
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--output", type=Path)
    mode.add_argument("--check", type=Path)
    args = parser.parse_args()
    report = run()
    if args.check:
        compare(report, json.loads(args.check.read_bytes()), ("chest",))
        print("All 92 decisions, labels and refits agree.")
    else:
        with args.output.open("xb") as stream:
            stream.write(canonical_json(report) + b"\n")
