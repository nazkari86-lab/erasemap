"""Regenerate new post-deletion continuations under the frozen rank-v1 design."""

import argparse
import gzip
import json
import random
import sys
from hashlib import sha256
from pathlib import Path

import torch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import generate_consensus as hand

gap = hand.gap
digits = hand.digits
ROOT = digits.ROOT
LOCK = "b71bd3db27ab3b85260965bbe70d291b92b07580486b643b6cf89d56f4e3f18e"
BUDGET = "cd6fee316f956d5763b74b7e2801783cbf39f1fd39e9019275ac9a7585e39b4e"
SEEDS = (2411, 2423, 2441)
MODES = "6b3aed6e979639208733d27037e5512f98fbdc3516633bbeb239c50519f13df0"


def splits(name):
    if name == "hand":
        train, people, probes, test = hand.load(ROOT / "hand-postures.zip")
        full = list(range(len(people)))
        random.Random(3535).shuffle(full)
        return (
            train,
            full,
            [(who, [v for v in full if people[v] != who], probes, test) for who in hand.TRAIN],
        )
    if name == "digits":
        train, (x, y) = digits.data()
        full = list(range(len(train[1])))
        random.Random(90210).shuffle(full)
        return (
            train,
            full,
            [
                (i, [v for j, v in enumerate(full) if j % 8 != i], x[:100], (x[100:], y[100:]))
                for i in range(8)
            ],
        )
    if name != "speech":
        raise ValueError("Unknown dataset")
    (x, y), speakers, ids = gap.data.load()
    full = [i for i, j in enumerate(ids) if j >= 5]
    random.Random(1441).shuffle(full)
    groups = []
    for i in range(6):
        kept = [v for v in full if speakers[v] != i]
        probes = [v for v, j in enumerate(ids) if speakers[v] != i and j in (3, 4)]
        test = [v for v, j in enumerate(ids) if speakers[v] != i and j < 3]
        groups.append((i, kept, x[probes], (x[test], y[test])))
    return (x, y), full, groups


def inputs(design, probes):
    clean = design[:8]
    anchors = probes[
        torch.tensor(
            digits.ref.select_pairs(hand.adam.predict([clean[0]], probes).tolist(), 20261214)
        )
    ]
    a, solved, *_ = hand.project(clean, anchors, grid=True)
    b, valid = hand.bracket(clean, anchors, grid=True)

    def width(v):
        return (v[:, 0] - v[:, 1]).norm(dim=1)

    common = torch.where((solved & (~valid | (width(a) <= width(b))))[:, None, None], a, b)
    parts = (common[solved | valid], b[valid], anchors.round(decimals=4))
    ids = {}
    groups = [
        [ids.setdefault(tuple(v), len(ids)) for v in block.flatten(0, 1).tolist()]
        for block in parts
    ]
    x = torch.tensor(list(ids))
    if len(ids) < 8 or not torch.isfinite(x).all() or not torch.equal(x, x.round(decimals=4)):
        raise ValueError("Unexpected probe grid")
    return x, groups


def cases(name, train, full, groups, seed, modes):
    x, y = train
    fit = hand.fit if name == "hand" else digits.fit
    prior = fit(train, full, seed)
    for index, (owner, kept, probes, test) in enumerate(groups):
        clean = fit(train, kept, seed)
        correct = int((hand.adam.predict([clean], test[0]) == test[1]).sum())
        zero = tuple(torch.zeros_like(w) for w in clean.weights)
        sources = [fit(train, kept, seed, True), fit(train, kept[:-64], seed)]
        starts = [clean, clean._replace(first=zero, second=zero)]
        starts.extend(clean._replace(first=s.first, second=s.second) for s in sources)
        stale = clean._replace(first=prior.first, second=prior.second)
        for rep in (0, 1):
            order = kept.copy()
            random.Random(seed * 1000 + index * 10 + rep).shuffle(order)
            batches = [(x[b], y[b]) for b in torch.tensor(order[:1600]).split(32)]
            models = [gap.advance(s, batches[0]) for s in starts]
            design = [gap.advance(s, b) for s in models for b in batches[1:9]]
            points, pool = inputs(design, probes)
            table = hand.labels(design, points).tolist()
            plans = choose(table, pool)
            subset = sorted({j for p in plans.values() for j in p})
            shifted = gap.advance(stale, batches[0])
            rows = [gap.advance(models[0], b) for b in batches[9:49]]
            tests = rows + [gap.advance(shifted, b) for b in batches[29:49]]
            tests += [gap.advance(s, batches[49]) for s in rows[20:40]]
            if modes:
                tests += [gap.advance(s, batches[49]) for s in rows[:20] + tests[40:60]]
            reported = hand.labels(tests, points[subset]).tolist()
            yield dict(
                name=name,
                seed=seed,
                owner=owner,
                rep=rep,
                quality=[correct, len(test[1])],
                pool=pool,
                design=table,
                selected=plans,
                samples=reported,
                grid=sha256(
                    json.dumps(points.tolist(), separators=(",", ":")).encode()
                ).hexdigest(),
            )
        print(name, seed, owner, correct, len(test[1]), flush=True)


if __name__ == "__main__":
    # Can also run from the portable kit with an installed erasemap module.
    sys.path.insert(0, str(ROOT.parent / "src"))
    from erasemap.rank_plan import choose

    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True, type=Path)
    variant = parser.add_mutually_exclusive_group()
    variant.add_argument("--budget", action="store_true")
    variant.add_argument("--modes", action="store_true")
    args = parser.parse_args()
    if args.budget and sha256((ROOT / "step-budget-v1.txt").read_bytes()).hexdigest() != BUDGET:
        raise ValueError("Budget plan changed")
    modes = args.modes or args.budget
    seeds = (2521, 2531, 2539) if args.budget else (2459, 2473, 2503) if modes else SEEDS
    protocol = BUDGET if args.budget else MODES if modes else LOCK
    if modes and sha256((ROOT / "rank-modes-v1.txt").read_bytes()).hexdigest() != MODES:
        raise ValueError("Modes study plan changed")
    if args.output.exists() or sha256((ROOT / "rank-v1.txt").read_bytes()).hexdigest() != LOCK:
        raise ValueError("Need new file and frozen plan")
    if torch.__version__.split("+")[0] != "2.12.0":
        raise ValueError("Use CPU PyTorch 2.12.0")
    torch.set_num_threads(1)
    torch.set_num_interop_threads(1)
    torch.set_default_dtype(torch.float64)
    torch.use_deterministic_algorithms(True)
    bank = []
    for key in ("hand", "digits", "speech"):
        data = splits(key)
        for seed in seeds:
            bank.extend(cases(key, *data, seed, modes))
    payload = dict(rows=bank, torch="2.12.0", protocol=protocol)
    raw = json.dumps(payload, separators=(",", ":")).encode()
    print("rows", len(bank), "raw", sha256(raw).hexdigest())
    with args.output.open("xb") as f:
        f.write(gzip.compress(raw, mtime=0))
