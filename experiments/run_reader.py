"""Reproduce the restricted single-reader study without selecting on outcomes."""

import argparse
from hashlib import sha256
from itertools import combinations
from pathlib import Path

from erasemap.cohort_head import fit
from erasemap.pair_archive import DELETIONS, edges, placement
from erasemap.pair_data import public
from erasemap.pair_replay import pack
from erasemap.proof_bundle import canonical_json
from erasemap.reader_packet import Request, issue, parse, rebuild, training_rows
from erasemap.reader_plan import frontier, select
from scripts.verify_reader_frontier import frontier as oracle

BASE = Path(__file__).resolve().parents[1] / "benchmark"
LOCK = {
    "reader-v1": "eb0c534c68043bb014f259c83c3b1526566a50418e8d233cd7effd052061dee3",
    "reader-extension-v1": "597650e4b33529ab668ea850b15c94601af3e412b03bc57dd119350b31bdf6bb",
}


def verify(condition):
    if not condition:
        raise ValueError("Disagreement detected")


def trial(name):
    dataset = public(name)
    counts = dataset.counts
    order = placement(counts)
    inv, files = pack(dataset, edges(order), "")
    blocks = tuple(training_rows(r, inv.dimensions) for r in dataset.train)
    totals = []
    for k in range(3):
        rec = dict(
            cases=0,
            feasible=0,
            strict=0,
            signed_only=0,
            strict_costs_more=0,
            refusal=0,
            disjoint=0,
            all_raw=0,
            rows_first=0,
            privacy_first=0,
            exposure_first=0,
            exposure_fast=0,
            tradeoff=0,
            full_rows=0,
            trace=None,
            example=None,
            price_example=None,
        )
        digest = sha256()
        for drop in DELETIONS:
            keep = tuple(i for i in range(8) if i not in drop)
            target = None
            for lost in ((), *((i,) for i in range(8))):
                for blocked in combinations(keep, k):
                    req = Request(
                        dataset.ids,
                        counts,
                        order,
                        drop,
                        lost,
                        blocked,
                        False,
                        8,
                        inv.dimensions,
                        inv.classes,
                    )
                    args = order, counts, drop, lost, blocked
                    options = req.options()
                    points = tuple(x.point for x in options)
                    verify(points == oracle(*args))
                    ordinary = frontier(*args, matching=True)
                    strict = frontier(*args, protect=True)
                    verify(bool(ordinary) == bool(strict))
                    if strict:
                        verify(not set(strict[0].exposed).intersection(blocked))
                    digest.update(
                        canonical_json(
                            [
                                drop,
                                lost,
                                blocked,
                                points,
                                [x.point for x in strict],
                                [x.point for x in ordinary],
                            ]
                        )
                    )
                    rec["cases"] += 1
                    rec["strict"] += bool(strict)
                    rec["disjoint"] += bool(ordinary)
                    rec["all_raw"] += not blocked
                    if not options:
                        verify(not strict)
                        continue
                    best = options[0]
                    cheap = select(options, 8)
                    verify(cheap is not None)
                    rec["feasible"] += 1
                    rec["full_rows"] += sum(counts[i] for i in keep)
                    rec["rows_first"] += cheap.cost
                    rec["privacy_first"] += best.cost
                    rec["exposure_first"] += len(best.exposed)
                    rec["exposure_fast"] += len(cheap.exposed)
                    if strict and select(strict, 8).cost > cheap.cost:
                        rec["strict_costs_more"] += 1
                    if len(best.exposed):
                        verify(select(options, len(best.exposed) - 1) is None)
                        rec["refusal"] += 1
                    case = dict(
                        drop=req.names(drop),
                        lost=[i + 1 for i in lost],
                        blocked=req.names(blocked),
                        minimum=req.explain(best),
                        cheapest=req.explain(cheap),
                    )
                    if cheap.cost < best.cost:
                        rec["tradeoff"] += 1
                        if rec["price_example"] is None:
                            rec["price_example"] = case
                    if not ordinary:
                        verify(not set(best.exposed).isdisjoint(blocked))
                        rec["signed_only"] += 1
                        if rec["example"] is None:
                            rec["example"] = case
                    # Set cap to the computed minimum. Publisher sees all blocks.
                    q = Request(
                        dataset.ids,
                        counts,
                        order,
                        drop,
                        lost,
                        blocked,
                        False,
                        len(best.exposed),
                        inv.dimensions,
                        inv.classes,
                    )
                    packet = issue(q, best, files, blocks)
                    requested, chosen, payload = parse(packet, sha256(packet).hexdigest())
                    verify(chosen == best and requested == q)
                    state = rebuild(requested, chosen, payload)
                    if target is None:
                        target = dataset.block(tuple(r for i in keep for r in dataset.train[i]))
                        model = fit(target)
                    verify(state == target and fit(state) == model)
        rec["trace"] = digest.hexdigest()
        totals.append(rec)
        print(
            name, k, rec["cases"], rec["feasible"], rec["signed_only"], rec["tradeoff"], flush=True
        )
    return dict(
        ids=dataset.ids,
        counts=counts,
        order=order,
        results=totals,
        primary=totals[1]["signed_only"] > 0,
        extension=totals[2]["signed_only"] > 0,
    )


def run():
    for name, key in LOCK.items():
        verify(sha256((BASE / (name + ".txt")).read_bytes()).hexdigest() == key)
    return canonical_json(dict(protocol=LOCK, mhealth=trial("mhealth"), har=trial("har"))) + b"\n"


if __name__ == "__main__":
    cmd = argparse.ArgumentParser()
    g = cmd.add_mutually_exclusive_group(required=True)
    g.add_argument("--check", type=Path)
    g.add_argument("--output", type=Path)
    opt = cmd.parse_args()
    result = run()
    if opt.check:
        verify(opt.check.read_bytes() == result)
    else:
        with opt.output.open("xb") as f:
            f.write(result)
