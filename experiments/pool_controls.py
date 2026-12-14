"""Additional controls for pool-v1, preserving every original history."""

import argparse
import json
from collections import Counter
from dataclasses import replace
from functools import lru_cache
from hashlib import sha256
from itertools import combinations
from pathlib import Path

from erasemap.pair_data import public
from erasemap.proof_bundle import canonical_json
from erasemap.reader_packet import request
from erasemap.reader_pool import History, decide, union, visible
from experiments.run_pool import BASE, LOSSES, require
from scripts.verify_pool_choice import best

LOCK = "09dd8b5a3ad8e3420960126f0450e58350367d93c05123d4fd4bc093c94a1028"


@lru_cache(maxsize=4096)
def candidates(q):
    front = {x.point for x in q.options()}
    return [(x, x.point in front) for x in q.tilings() if len(x.exposed) <= q.cap]


def measure(name, reference):
    data = public(name)
    q0 = request(data, (0,), (), (), True, 1)
    totals = {}
    example = {}
    trace = sha256()
    for cap in (1, 3, 5):
        counts = {}
        for owner in range(8):
            others = [i for i in range(8) if i != owner]
            probes = [
                (k, tuple(sorted((*added, owner))), ())
                for j, k in enumerate(("same", "one", "two"))
                for added in combinations(others, j)
            ]
            if cap == 3:
                probes.extend(("block", (owner,), (i,)) for i in others)
            for first in LOSSES:
                original = replace(q0, drop=(owner,), lost=first, cap=cap)
                initial = original.selected()
                history = History().add(original, initial)
                for second in LOSSES:
                    for kind, drop, blocked in probes:
                        q = replace(original, drop=drop, lost=second, blocked=blocked)
                        d = decide(q, history)
                        protected = set(drop + blocked)
                        expected = best(
                            q.order,
                            q.counts,
                            drop,
                            second,
                            blocked,
                            history.files,
                            history.raw,
                            tuple(sorted(protected)),
                            cap,
                        )
                        require(d.point == expected)
                        levels = [None] * 4
                        for c, front in candidates(q):
                            pooled = visible(
                                q.order,
                                union(history.files, c.files),
                                union(history.raw, tuple(i for i, _ in c.raw)),
                            )
                            if protected.intersection(pooled) or len(pooled) > cap:
                                continue
                            cost = (c.cost, len(pooled), len(c.files))
                            start = 0 if c == d.alone else 1 if c == initial else 2 if front else 3
                            for j in range(start, 4):
                                if levels[j] is None or levels[j] > cost:
                                    levels[j] = cost
                        require(levels[-1] == expected)
                        trace.update(canonical_json(levels))
                        x = counts.setdefault(kind, Counter())
                        x["cases"] += 1
                        for level, point in zip(
                            ("gate", "reuse", "front", "exact"), levels, strict=True
                        ):
                            x[level] += point is not None
                            if point is not None:
                                x[level + "_costlier"] += point[0] > expected[0]
                                x[level + "_cost_gap"] += point[0] - expected[0]
                        if d.choice and not levels[2] and not example:
                            example = dict(
                                cap=cap,
                                kind=kind,
                                original=original.explain(initial),
                                first=original.names(original.drop),
                                excluded=q.names(q.drop),
                                blocked=q.names(q.blocked),
                                loss1=[i + 1 for i in first],
                                loss2=[i + 1 for i in second],
                                choice=q.explain(d.choice),
                                before=q.names(d.before),
                                pooled=q.names(d.after),
                                single_front=[c.point for c in q.options()],
                            )
        for k, row in counts.items():
            ref = reference["rows"][str(cap)]["groups"][k]
            require(
                (row["cases"], row["gate"], row["exact"])
                == (ref["cases"], ref["gate"], ref["accepted"])
            )
            totals.setdefault(k, Counter()).update(row)
    return dict(totals=totals, witness=example, trace=trace.hexdigest())


def run():
    require(sha256((BASE / "pool-controls-v1.txt").read_bytes()).hexdigest() == LOCK)
    ref = json.loads((BASE / "results/pool-v1.json").read_bytes())
    outcomes = {name: measure(name, ref["results"][name]) for name in ("mhealth", "har", "emg")}
    return canonical_json(dict(protocol=LOCK, results=outcomes)) + b"\n"


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    cmd = p.add_mutually_exclusive_group(required=True)
    cmd.add_argument("--check", type=Path)
    cmd.add_argument("--output", type=Path)
    args = p.parse_args()
    result = run()
    if args.check:
        require(args.check.read_bytes() == result)
    else:
        with args.output.open("xb") as f:
            f.write(result)
    for key, x in json.loads(result)["results"].items():
        print(
            key,
            {
                k: [r[f] for f in ("cases", "gate", "reuse", "front", "exact")]
                for k, r in x["totals"].items()
            },
        )
