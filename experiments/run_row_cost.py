"""Supplementary event-by-event correctness and paired work measurements, in memory."""

import argparse
import gc
import json
import platform
import random
from bisect import bisect_left
from dataclasses import replace
from hashlib import sha256
from itertools import permutations
from pathlib import Path
from statistics import median
from time import perf_counter_ns

from erasemap.basket import DATA, bank, digest, init, joint, load, metrics, step, train
from erasemap.row_replay import execute, plan

PROTOCOL = "145bc496b8a84bd4e55da4cc8e6615eb1e9c3cba838617771a5181d7749a00bb"
ROOT = Path(__file__).resolve().parents[1] / "benchmark"
ORDER = list(permutations(("scratch", "suffix", "selective")))


class Study:
    def __init__(self, source):
        self.history = load(source)
        self.archive = bank(source)
        self.events = self.history.train
        self.keys = frozenset(self.archive.records)
        self.index = {}
        for i, rows in enumerate(self.events):
            for r in rows:
                self.index.setdefault(r, []).append(i)
        self.owners = sorted(set(self.history.owners))
        random.Random(491).shuffle(self.owners)

    def suffix(self, removed):
        start = min(removed)
        state = {}
        for r, positions in self.index.items():
            idx = bisect_left(positions, start)
            state[r] = self.archive.read((positions[idx - 1], r)) if idx else init(r)
        for i in range(start, len(self.events)):
            if i not in removed:
                state.update(step(state, self.events[i]))
        return state

    def scratch(self, removed):
        return train(self.history, removed)[0]

    def selective(self, removed):
        spec = plan(self.events, removed, self.keys)
        return execute(self.events, spec, init, lambda _, values: joint(values), self.archive.read)

    def measure(self, index, owner):
        removed = self.history.remove(owner)
        models = {}
        times = {}
        for method in ORDER[index % len(ORDER)]:
            compute = getattr(self, method)
            begin = perf_counter_ns()
            result = compute(removed)
            times[method] = perf_counter_ns() - begin
            models[method] = result
        spec = plan(self.events, removed, self.keys)
        future = self.events[
            spec.affected[0]
            if spec.affected
            else next(i for i in range(len(self.events)) if i not in removed)
        ]
        before = {digest(model) for model in models.values()}
        after = {digest(model | step(model, future)) for model in models.values()}
        if len(before) != 1 or len(after) != 1:
            raise ValueError("State or continuation differs from fresh training")
        clean = models["scratch"]
        stale = {r: replace(self.archive.current[r], w=val.w) for r, val in clean.items()}
        test = tuple(e for u, e in self.history.test if u != owner)
        actual = metrics(stale | step(stale, future), test)
        ref = metrics(clean | step(clean, future), test)
        return dict(
            owner=owner,
            ns=times,
            state=before.pop(),
            next=after.pop(),
            replay=len(spec.replay),
            suffix=len(self.events) - min(removed) - len(removed),
            changed=sum(x != y for x, y in zip(actual, ref, strict=True)),
            flips=sum((x > 0) != (y > 0) for x, y in zip(actual, ref, strict=True)),
            pairs=len(test),
        )

    def run(self, source):
        self.measure(0, self.owners[0])
        rows = []
        for i, owner in enumerate(self.owners):
            if i % 100 == 0:
                print(source, i, len(self.owners), flush=True)
                gc.collect()
            rows.append(self.measure(i, owner))
        return rows


def validate(source, rows):
    original = json.loads((ROOT / "results/row-replay-v1.json").read_bytes())["results"][source]
    history = load(source)
    owners = sorted(set(history.owners))
    random.Random(491).shuffle(owners)
    if [r["owner"] for r in rows] != owners:
        raise ValueError("Missing or reordered owners")
    for name in ("replay", "suffix"):
        if sum(r[name] for r in rows) != original["work"]["1"][name]:
            raise ValueError("Work counts differ")
    by = {r["owner"]: r for r in rows}
    for r in original["checks"]:
        entry = by[r["owner"]]
        if (entry["state"], entry["next"], entry["changed"], entry["flips"]) != (
            r["reference"],
            r["after"],
            r["stale"]["after"],
            r["stale"]["flips"],
        ):
            raise ValueError("Prior numerical check differs")
    for r in rows:
        if any(type(r["ns"][m]) is not int or r["ns"][m] <= 0 for m in ORDER[0]):
            raise ValueError("Invalid measurement")
    return dict(
        owners=len(rows),
        totals_ns={m: sum(r["ns"][m] for r in rows) for m in ORDER[0]},
        median_ns={m: median(r["ns"][m] for r in rows) for m in ORDER[0]},
        slower=sum(r["ns"]["selective"] > r["ns"]["suffix"] for r in rows),
        zero=sum(not r["replay"] for r in rows),
        cases_changed=sum(r["changed"] > 0 for r in rows),
        cases_flipped=sum(r["flips"] > 0 for r in rows),
        **{m: sum(r[m] for r in rows) for m in ("changed", "flips", "pairs", "replay", "suffix")},
    )


def fixed(rows):
    return [{k: v for k, v in row.items() if k != "ns"} for row in rows]


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--output", type=Path)
    g.add_argument("--check", type=Path)
    args = p.parse_args()
    if sha256((ROOT / "row-cost-v1.txt").read_bytes()).hexdigest() != PROTOCOL:
        raise ValueError("Protocol changed")
    result = dict(
        protocol=PROTOCOL,
        python=platform.python_version(),
        machine=platform.machine(),
        os=platform.system(),
        results={},
    )
    for s in sorted(DATA):
        rows = Study(s).run(s)
        summary = validate(s, rows)
        result["results"][s] = dict(rows=rows, summary=summary)
        print(s, summary, flush=True)
    if args.output:
        with args.output.open("x") as f:
            json.dump(result, f, separators=(",", ":"), sort_keys=True)
            f.write("\n")
    else:
        prior = json.loads(args.check.read_bytes())
        for s in sorted(DATA):
            doc = prior["results"][s]
            if (
                prior["protocol"] != PROTOCOL
                or validate(s, doc["rows"]) != doc["summary"]
                or fixed(doc["rows"]) != fixed(result["results"][s]["rows"])
            ):
                raise SystemExit("Changed result")
        print("Verified all exact states. Elapsed times naturally vary.")
