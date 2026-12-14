"""Paired, offline test of exact recovery without disclosing component blocks."""

import argparse
import json
from collections import Counter
from dataclasses import asdict, replace
from functools import lru_cache
from hashlib import sha256
from itertools import combinations
from pathlib import Path

from erasemap.cohort_head import fit
from erasemap.pair_archive import DELETIONS, edges
from erasemap.pair_data import public
from erasemap.pair_replay import pack
from erasemap.proof_bundle import canonical_json
from erasemap.reader_packet import issue, pin, read_packet, request, training_rows
from erasemap.reader_pool import History, decide
from erasemap.reader_total import decide_total, decode_total, encode_total, from_allowed
from erasemap.ridge_state import gap
from erasemap.total_span import survivors
from experiments.run_pool import BASE, LOCK, LOSSES, require
from scripts.verify_normalized_head import reference
from scripts.verify_pool_choice import best
from scripts.verify_total_span import exposed

PROTOCOL = "c5afa550c808bc862204fa389d8f5d8b4c52b6f11ad3ba356edfa4f250a2b640"


def verify_targets(data, q0):
    sizes = Counter()
    ref_states = {}
    info, files = pack(data, edges(q0.order), "")
    raw = tuple(training_rows(rows, info.dimensions) for rows in data.train)
    extra = data.test[:12]
    require(len(extra) == 12)
    update = data.block(extra)
    trace = sha256()
    worst = 0.0
    for drop in DELETIONS:
        q = replace(q0, drop=drop)
        rows = tuple(r for i, group in enumerate(data.train) if i not in drop for r in group)
        ref = data.block(rows)
        ref_states[drop] = ref
        head = fit(ref)
        b = encode_total(q, ref)
        out = read_packet(b, pin(b))
        require(out["state"] == ref.digest and out["excluded"] == q.names(drop))
        require(all(out["model"][key] == v for key, v in asdict(head).items()))
        _, r = decode_total(b, pin(b))
        continued = data.block(rows + extra)
        require(r == ref and r.combine(update) == continued)
        require(fit(r.combine(update)) == fit(continued))
        center, scale, weights = reference(rows, data.classes)
        err = max(gap(weights, head.weights), gap((center, scale), (head.center, head.scale)))
        worst = max(worst, err)
        require(err <= 1e-8)
        prior = issue(q, q.selected(), files, raw)
        sizes["P"] += len(prior)
        sizes["F"] += len(b)
        sizes["wins" if len(b) < len(prior) else "losses" if len(b) > len(prior) else "ties"] += 1
        trace.update(canonical_json([drop, pin(b), len(prior), r.digest, continued.digest]))
    print("targets", len(ref_states), "max QR deviation", worst, flush=True)
    return ref_states, dict(
        sizes=sizes,
        targets=len(ref_states),
        stable=trace.hexdigest(),
        qr_within_tolerance=worst <= 1e-8,
    )


@lru_cache(maxsize=8192)
def attainable(q):
    return best(q.order, q.counts, q.drop, q.lost, q.blocked, (), (), (), 8)


def study(name, previous):
    data = public(name)
    q0 = request(data, (0,), (), (), True, 8)
    targets, report = verify_targets(data, q0)
    checks = set()
    rows = {}
    trace = sha256()
    examples = {}
    for cap in (1, 3, 5):
        groups = {k: Counter() for k in ("same", "one", "two")}
        if cap == 3:
            groups["block"] = Counter()
        skipped = 0
        for owner in range(8):
            rest = [i for i in range(8) if i != owner]
            for first_loss in LOSSES:
                first = replace(q0, drop=(owner,), lost=first_loss, cap=cap)
                c = decide(first, History()).choice
                if not c:
                    skipped += 1
                    continue
                require(c == first.selected())
                prior = History().add(first, c)
                totals = History().add_total(first)
                for second_loss in LOSSES:
                    base = replace(first, lost=second_loss)
                    for kind, group in groups.items():
                        n = {"same": 0, "one": 1, "two": 2, "block": 1}[kind]
                        for extra in combinations(rest, n):
                            if kind == "block":
                                q = replace(base, blocked=extra)
                            else:
                                q = replace(base, drop=tuple(sorted((owner, *extra))))
                            d = decide(q, prior)
                            f = decide_total(q, prior)
                            t = decide_total(q, prior, full=True)
                            u = decide_total(q, totals, full=True)
                            keep = survivors(q.drop)
                            projected = exposed(q.order, prior.files, prior.raw, (keep,))
                            only = exposed(q.order, (), (), (survivors(first.drop), keep))
                            require(projected == f.exposed == t.exposed and only == u.exposed)
                            forbidden = set(q.drop + q.blocked)
                            ok = len(projected) <= cap and forbidden.isdisjoint(projected)
                            ok_u = len(only) <= cap and forbidden.isdisjoint(only)
                            cost = attainable(q)
                            require((cost is None) == (f.local is None))
                            if cost is not None:
                                require(cost[0] == f.local.cost)
                            p = bool(d.choice)
                            allowed = f.status == "READY"
                            require(allowed == (ok and cost is not None))
                            require((t.status == "READY") == ok and (u.status == "READY") == ok_u)
                            require(not p or (allowed and set(projected) <= set(d.after)))
                            group["cases"] += 1
                            group["P"] += p
                            group["F"] += allowed
                            group["T"] += ok
                            group["U"] += ok_u
                            group["added"] += allowed and not p
                            group["strictly_less"] += p and len(projected) < len(d.after)
                            group["availability"] += ok and not allowed
                            group["forbidden"] += not ok
                            if p:
                                group["exposed_P"] += len(d.after)
                                group["exposed_F_shared"] += len(projected)
                            if allowed:
                                c2 = f.local
                                if (q.drop, c2) not in checks:
                                    state = from_allowed(q, data, c2)
                                    require(state == targets[q.drop])
                                    b = encode_total(q, state)
                                    require(decode_total(b, pin(b))[1] == targets[q.drop])
                                    checks.add((q.drop, c2))
                                if not p and kind not in examples:
                                    examples[kind] = dict(
                                        cap=cap,
                                        first=q.names(first.drop),
                                        first_loss=first_loss,
                                        second_loss=second_loss,
                                        drop=q.names(q.drop),
                                        blocked=q.names(q.blocked),
                                        prior=q.names(f.before),
                                        after=q.names(projected),
                                        previous_status=d.status,
                                        read=c2.cost,
                                    )
                            trace.update(
                                canonical_json(
                                    [
                                        owner,
                                        first_loss,
                                        second_loss,
                                        q.drop,
                                        q.blocked,
                                        cap,
                                        d.status,
                                        f.status,
                                        t.status,
                                        u.status,
                                        projected,
                                        only,
                                    ]
                                )
                            )
        old = previous["rows"][str(cap)]
        require(old["skipped"] == skipped == 0)
        for k, g in groups.items():
            require(
                (g["cases"], g["P"]) == (old["groups"][k]["cases"], old["groups"][k]["accepted"])
            )
        rows[str(cap)] = groups
        print(
            name,
            cap,
            len(checks),
            [(k, g["cases"], g["P"], g["F"]) for k, g in groups.items()],
            flush=True,
        )
    totals_by_kind = {}
    for g in rows.values():
        for k, v in g.items():
            totals_by_kind.setdefault(k, Counter()).update(v)
    return dict(
        **report,
        rows=rows,
        totals=totals_by_kind,
        checks=len(checks),
        trace=trace.hexdigest(),
        examples=examples,
        primary=totals_by_kind["two"]["added"] > 0,
    )


def run():
    for name, lock in dict(LOCK, **{"total-v1": PROTOCOL}).items():
        require(sha256((BASE / (name + ".txt")).read_bytes()).hexdigest() == lock)
    prior = (BASE / "results/pool-v1.json").read_bytes()
    require(
        sha256(prior).hexdigest()
        == "9ab4a68ca7d013dfec9ec44495bd7648d6f6fd76c254d57a9bf1f88f239e20d9"
    )
    refs = json.loads(prior)["results"]
    results = {n: study(n, refs[n]) for n in ("mhealth", "har", "emg")}
    return canonical_json(dict(protocol=PROTOCOL, results=results)) + b"\n"


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--check", type=Path)
    g.add_argument("--output", type=Path)
    args = p.parse_args()
    result = run()
    if args.check:
        require(args.check.read_bytes() == result)
        print("Сверены все четыре варианта, история и продолжение обучения.")
    else:
        with args.output.open("xb") as f:
            f.write(result)
