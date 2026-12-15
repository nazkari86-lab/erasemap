"""Paired comparison of exact suffix and compiled replay, all full-log cases."""

import argparse
import json
import platform
import random
from hashlib import sha256
from pathlib import Path
from statistics import median
from time import perf_counter_ns

from erasemap.basket import DATA, digest, indexed, step
from erasemap.row_replay import RowIndex
from experiments.run_row_cost import ROOT, Study

PROTOCOL = "becf19fa93e6fa39e9582f9f014e3d6b7968f4f16eb2ea06cbede8b12b7fa41e"


def summarize(rows):
    return dict(
        totals_ns={k: sum(r[k] for r in rows) for k in ("indexed", "suffix")},
        median_ns={k: median(r[k] for r in rows) for k in ("indexed", "suffix")},
        slower=sum(r["indexed"] > r["suffix"] for r in rows),
    )


def run(source, truth):
    trial = Study(source)
    events = trial.events
    start = perf_counter_ns()
    lookup = {}
    for i, rows in enumerate(events):
        for r in rows:
            lookup.setdefault(r, []).append(i)
    second = perf_counter_ns()
    index = RowIndex.compile(events)
    third = perf_counter_ns()
    if lookup != trial.index:
        raise ValueError("Suffix index differs")
    trial.index = lookup
    owners = sorted(truth)
    random.Random(913).shuffle(owners)

    def measure(who, reverse):
        skip = trial.history.remove(who)
        if reverse:
            t = perf_counter_ns()
            recovered, replay, _ = indexed(trial.history, skip, trial.archive, index)
            mid = perf_counter_ns()
            full = trial.suffix(skip)
            end = perf_counter_ns()
        else:
            t = perf_counter_ns()
            full = trial.suffix(skip)
            mid = perf_counter_ns()
            recovered, replay, _ = indexed(trial.history, skip, trial.archive, index)
            end = perf_counter_ns()
        ref = truth[who]
        event = events[
            replay[0] if replay else next(i for i in range(len(events)) if i not in skip)
        ]
        if len(replay) != ref["replay"]:
            raise ValueError("Changed plan")
        for model in (full, recovered):
            if digest(model) != ref["state"] or digest(model | step(model, event)) != ref["next"]:
                raise ValueError("Divergence from prior cold execution")
        return dict(
            owner=who,
            indexed=mid - t if reverse else end - mid,
            suffix=end - mid if reverse else mid - t,
            state=ref["state"],
            next=ref["next"],
        )

    measure(owners[0], True)
    results = []
    for round_id in (0, 1):
        entries = list(enumerate(owners))
        if round_id:
            entries.reverse()
        rows = [measure(u, bool((i + round_id) % 2)) for i, u in entries]
        totals = summarize(rows)
        print(source, round_id, totals, flush=True)
        results.append(dict(summary=totals, rows=rows))
    return dict(
        rounds=results,
        suffix_build_ns=second - start,
        index_build_ns=third - second,
        rows=len(index.last),
        predecessors=sum(map(len, index.predecessor)),
        links=sum(map(len, index.following)),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--output", type=Path)
    g.add_argument("--check", type=Path)
    args = p.parse_args()
    if sha256((ROOT / "row-index-v1.txt").read_bytes()).hexdigest() != PROTOCOL:
        raise ValueError("Wrong design")
    observed = json.loads((ROOT / "results/row-cost-v1.json").read_bytes())
    result = dict(protocol=PROTOCOL, python=platform.python_version(), results={})
    for s in sorted(DATA):
        result["results"][s] = run(s, {r["owner"]: r for r in observed["results"][s]["rows"]})
    if args.output:
        with args.output.open("x") as f:
            json.dump(result, f, separators=(",", ":"), sort_keys=True)
            f.write("\n")
    else:
        baseline = json.loads(args.check.read_bytes())
        if baseline["protocol"] != PROTOCOL:
            raise SystemExit("Invalid experiment id")
        for s in sorted(DATA):
            new, old = result["results"][s], baseline["results"][s]
            if any(new[k] != old[k] for k in ("rows", "predecessors", "links")):
                raise SystemExit("Changed graph")
            for a, b in zip(new["rounds"], old["rounds"], strict=True):
                if summarize(b["rows"]) != b["summary"]:
                    raise SystemExit("Inconsistent totals")
                for x, y in zip(a["rows"], b["rows"], strict=True):
                    if any(x[k] != y[k] for k in ("owner", "state", "next")):
                        raise SystemExit("Inconsistent states")
        print("Verified both rounds. Elapsed times can vary.")
