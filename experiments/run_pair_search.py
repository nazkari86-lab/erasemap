"""Exact endpoints and mixed loss policy for balanced and unbalanced components."""

import argparse
import json
from collections import Counter
from fractions import Fraction
from hashlib import sha256
from itertools import combinations, pairwise, permutations
from pathlib import Path

from erasemap.pair_archive import placement, rank
from erasemap.pair_data import LOCK, public
from experiments.pair_minimax import PEOPLE, bills, expense, layouts, lower
from scripts.verify_pair_rank import count, isolated

STUDY = "b59ce428debfa97c3159437adc42eb577f19c2c7661b40b637f2cf8b86cd8098"


def variants(graph):
    seen = set()
    for perm in permutations(PEOPLE):
        edges = tuple(sorted(tuple(sorted((perm[i], perm[j]))) for i, j in graph))
        if edges not in seen:
            seen.add(edges)
            yield perm, edges


def exact(tariff, initial, weights):
    signatures = set(initial)
    for menus in tariff:
        signatures.update(menus)
    look = {s: i for i, s in enumerate(sorted(signatures))}
    base = Counter(look[s] for s in initial)
    options = Counter(tuple(look[s] for s in menus) for menus in tariff)
    active = {v for s in look for v in s}
    subsets = {m: tuple(i for i in PEOPLE if (m >> i) & 1) for m in active}

    def evaluate(perm):
        w = [weights[i] for i in perm]
        mins = {m: min(w[i] for i in v) for m, v in subsets.items()}
        costs = [sum(mins[i] for i in s) for s in look]
        fixed = sum(costs[i] * n for i, n in base.items())
        worst = sum(n * max(costs[i] for i in offer) for offer, n in options.items())
        return fixed, worst

    return evaluate


def frontier(values):
    # Recover the lower envelope over a continuous mixture, with rational breakpoints.
    pareto = []
    for a, b in sorted(values):
        if not pareto or b < pareto[-1][1]:
            pareto.append((a, b))
    points = {Fraction(0), Fraction(1)}
    for (a, b), (c, d) in combinations(pareto, 2):
        p = Fraction(c - a, b - d + c - a)
        if 0 < p < 1:
            points.add(p)

    def score(p):
        return min(pareto, key=lambda q: ((1 - p) * q[0] + p * q[1], q))

    spans = []
    ordered = sorted(points)
    for i, j in pairwise(ordered):
        a, b = score((i + j) / 2)
        if spans and spans[-1]["intact"] == a:
            spans[-1]["end"] = str(j)
        else:
            spans.append(dict(start=str(i), end=str(j), intact=a, worst=b, edges=values[a, b]))
    checks = {str(k): list(score(Fraction(k, 100))) for k in (0, 10, 25, 50, 100)}
    return spans, checks


def study(tables, name):
    data = public(name)
    weights = data.counts
    wr, nr, order = rank(placement(weights), weights)
    dup = 22 * sum(weights)
    if not nr < dup < wr:
        raise ValueError("Need crossing of the two reference policies")
    values = {}
    nominated = 0
    evaluated = 0
    worst_bounds = []
    for graph, n, invoice, initial in tables:
        nominal = sum(sum(sorted(weights)[: len(v)]) for v in initial)
        bound = lower(invoice, weights)
        worst_bounds.append(bound)
        # Linear lower bound vs min of two upper bounds: test each segment endpoint.
        if (
            nominal > nr
            and bound > dup
            and nominal * (wr - dup) + bound * (dup - nr) > dup * (wr - nr)
        ):
            continue
        nominated += 1
        evaluate = exact(invoice, initial, weights)
        tested = 0
        for perm, arcs in variants(graph):
            tested += 1
            key = evaluate(perm)
            values[key] = min(values.get(key, arcs), arcs)
        if tested != n:
            raise ValueError("Orbit size mismatch")
        evaluated += tested
    spans, mix = frontier(values)
    return dict(
        ids=data.ids,
        counts=weights,
        ring=order,
        ring_cost=[nr, wr],
        duplicate=dup,
        types=nominated,
        evaluated=evaluated,
        frontier=spans,
        mix=mix,
        second_bound=sorted(worst_bounds)[1],
    )


def run():
    base = Path(__file__).resolve().parents[1] / "benchmark"
    for name, pin in [("pair-minimax", STUDY), ("paired-recovery", LOCK)]:
        if sha256((base / (name + "-v1.txt")).read_bytes()).hexdigest() != pin:
            raise ValueError("Protocol mismatch")
    tables = []
    unit = Counter()
    for g, n in layouts():
        if isolated(g):
            raise ValueError("Singleton breach")
        inv = bills(g)
        tables.append((g, n, inv, expense(g)))
        unit[lower(inv, (1,) * 8)] += 1
    total = sum(n for _, n, _, _ in tables)
    if total != count(8, 8):
        raise ValueError("Recurrence disagrees")
    return dict(
        protocol=STUDY,
        classes=len(tables),
        labeled=total,
        equal={str(k): v for k, v in sorted(unit.items())},
        datasets={k: study(tables, k) for k in ("mhealth", "har")},
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--check", type=Path)
    g.add_argument("--output", type=Path)
    args = p.parse_args()
    result = run()
    raw = json.dumps(result, sort_keys=True, separators=(",", ":")) + "\n"
    if args.check:
        if raw.encode() != args.check.read_bytes():
            raise ValueError("Unexpected archive search")
    else:
        with args.output.open("x") as f:
            f.write(raw)
    print(result["classes"], result["labeled"])
    for name, data in result["datasets"].items():
        print(name, data["frontier"])
