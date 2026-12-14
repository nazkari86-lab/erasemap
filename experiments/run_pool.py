"""Frozen repeated-release study. All training rows come from packaged fixtures."""

import argparse
import json
from collections import Counter
from dataclasses import replace
from hashlib import sha256
from itertools import combinations
from pathlib import Path

from erasemap.cohort_head import fit
from erasemap.pair_archive import edges
from erasemap.pair_data import public
from erasemap.pair_replay import pack
from erasemap.proof_bundle import canonical_json
from erasemap.reader_packet import issue, parse, pin, rebuild, request, training_rows
from erasemap.reader_pool import History, decide
from scripts.verify_pool_choice import best

BASE = Path(__file__).resolve().parents[1] / "benchmark"
LOCK = {
    "pool-v1": "5a612c6b01472b30327d26b937a2994e20b2a6cbbc059049a5a3f5af2ac725a3",
    "pool-amendment-v1": "e442528876f99532f9aaf77423d59a07c158b4d286a9bc0a7f470452c077e833",
}
LOSSES = [(), *((i,) for i in range(8))]


def require(ok):
    if not ok:
        raise ValueError("Mismatch with the registered protocol")


def study(name):
    data = public(name)
    q0 = request(data, (0,), (), (), True, 1)
    info, files = pack(data, edges(q0.order), "")
    raw = tuple(training_rows(rows, info.dimensions) for rows in data.train)
    plans = set()
    targets = {}
    trace = sha256()
    examples = {}

    def verify(q, c):
        key = (q.drop, c)
        if key in plans:
            return
        b = issue(q, c, files, raw)
        req, choice, parts = parse(b, pin(b))
        require(req == q and choice == c)
        state = rebuild(req, choice, parts)
        if q.drop not in targets:
            ref = data.block(
                tuple(r for i, rows in enumerate(data.train) if i not in q.drop for r in rows)
            )
            targets[q.drop] = (ref, fit(ref))
        require((state, fit(state)) == targets[q.drop])
        plans.add(key)

    def score(q, h, first, x):
        d = decide(q, h)
        ref = best(
            q.order, q.counts, q.drop, q.lost, q.blocked, h.files, h.raw, d.protected, d.limit
        )
        require(ref == d.point)
        c = d.alone
        passed = (
            c is not None and len(d.naive) <= q.cap and not set(d.naive).intersection(d.protected)
        )
        x["cases"] += 1
        x["standalone"] += c is not None
        x["gate"] += passed
        x["accepted"] += bool(d.choice)
        x["over"] += bool(c and len(d.naive) > q.cap)
        x["forbidden"] += bool(c and set(d.naive).intersection(d.protected))
        trace.update(
            canonical_json(
                [first.lost, q.drop, q.lost, q.blocked, q.cap, d.status, d.point, d.naive, d.after]
            )
        )
        if d.choice:
            require(c is not None and d.choice.cost >= c.cost)
            verify(q, d.choice)
            x["extra_rows"] += d.choice.cost - c.cost
            x["rerouted"] += d.choice != c
            x["rescued"] += not passed
            if not passed:
                k = f"cap{q.cap}"
                if k not in examples:
                    examples[k] = dict(
                        excluded=q.names(q.drop),
                        first=q.names(first.drop),
                        before=q.names(d.before),
                        lost1=[i + 1 for i in first.lost],
                        lost2=[i + 1 for i in q.lost],
                        blocked=q.names(q.blocked),
                        after=q.names(d.after),
                        naive=q.names(d.naive),
                        plan=q.explain(d.choice),
                        original=q.explain(c),
                    )
        else:
            require(not passed)
            x[d.status] += 1

    rows = {}
    for cap in (1, 3, 5):
        groups = {k: Counter() for k in ("same", "one", "two")}
        if cap == 3:
            groups["block"] = Counter()
        skipped = 0
        for owner in range(8):
            others = [i for i in range(8) if i != owner]
            for loss in LOSSES:
                first = replace(q0, drop=(owner,), lost=loss, cap=cap)
                c = decide(first, History()).choice
                if c is None:
                    skipped += 1
                    continue
                require(c == first.selected())
                verify(first, c)
                h = History().add(first, c)
                for second in LOSSES:
                    base = replace(first, lost=second)
                    for j, kind in enumerate(("same", "one", "two")):
                        for extra in combinations(others, j):
                            q = replace(base, drop=tuple(sorted((owner, *extra))))
                            score(q, h, first, groups[kind])
                    if cap == 3:
                        for other in others:
                            score(replace(base, blocked=(other,)), h, first, groups["block"])
        rows[str(cap)] = dict(skipped=skipped, groups=groups)
        print(
            name,
            cap,
            skipped,
            [(k, x["cases"], x["gate"], x["accepted"]) for k, x in groups.items()],
            flush=True,
        )
    return dict(
        rows=rows,
        counts=data.counts,
        ids=data.ids,
        order=q0.order,
        trace=trace.hexdigest(),
        models=len(targets),
        checks=len(plans),
        primary=any(r["groups"]["same"]["rescued"] > 0 for r in rows.values()),
        examples=examples,
    )


def run():
    for k, digest in LOCK.items():
        require(sha256((BASE / (k + ".txt")).read_bytes()).hexdigest() == digest)
    return (
        canonical_json(
            dict(protocol=LOCK, results={n: study(n) for n in ("mhealth", "har", "emg")})
        )
        + b"\n"
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--check", type=Path)
    g.add_argument("--output", type=Path)
    args = p.parse_args()
    result = run()
    if args.check:
        require(result == args.check.read_bytes())
        print("Сверены все решения, отказы и уникальные планы.")
    else:
        with args.output.open("xb") as f:
            f.write(result)
    for name, data in json.loads(result)["results"].items():
        print(name, data["checks"], data["primary"])
