"""Per-query target-vector access, keeping the complete physical score scan explicit."""

import argparse
import json
from pathlib import Path

import numpy as np

from erasemap.bounded import Manifest
from scripts.audit_bank77 import ROOT, canonical, require, sha
from scripts.verify77 import load

BASE = ROOT / "benchmark/reads"


def read_json(name):
    return json.loads((BASE / name).read_bytes())


def order(seed, t, field, indices):
    return sorted(indices, key=lambda i: sha(f"{seed}/{t}/{field}/{i}".encode()))


def design(t, legacy=False):
    if legacy:
        doc = load("transition-mac.json")["trials"][t]
        removed = load("fixed-mac.json")["trials"][t]["removed"]
        return removed, doc["orders"]["restricted"], [(r[0], r[1]) for r in doc["sample"]]
    seed = read_json("pulse.json")["randomness"]
    labels = load("source.json")["train_labels"]
    rows = order(seed, t, "drop", range(len(labels)))
    drop = [next(i for i in rows if labels[i] == c) for c in range(77)]
    writes = order(seed, t, "write", range(77))
    queries = order(seed, t, "query", range(3080))
    return drop, writes, [(i, 1 + r % 76) for r, i in enumerate(queries)]


def centers(sums):
    return np.rint((2**20) * sums / np.linalg.norm(sums, axis=1, keepdims=True)).astype(np.int64)


def evaluate(bank, t, legacy):
    drop, writes, requests = design(t, legacy)
    train = bank[:10003]
    queries = bank[10003:]
    labels = np.array(load("source.json")["train_labels"])
    require(labels[drop].tolist() == list(range(77)), "Wrong deletion")
    sums = np.zeros((77, 768), dtype=np.int64)
    np.add.at(sums, labels, train)
    old = centers(sums)
    clean = centers(sums - train[drop])
    # Oracle re-aggregates retained training rows, rather than using the update formula.
    retained = np.zeros_like(sums)
    keep = np.ones(len(train), dtype=bool)
    keep[drop] = False
    np.add.at(retained, labels[keep], train[keep])
    direct = centers(retained)
    require(np.array_equal(clean, direct), "Rebuild mismatch")
    target = queries @ direct.T
    expected = np.argsort(-target, kind="stable", axis=1)[:, :5]
    state = old.tolist()
    source = clean.tolist()
    manifest = Manifest.freeze(state, source)
    require(len(manifest.changes) == 77, "Expected 77 different centers")
    records = []
    for cut, j in enumerate(writes[:-1], 1):
        state[j] = source[j]
        snap = manifest.bind(state)
        require(len(snap.pending) == 77 - cut, "Wrong prefix")
        for i, c in requests:
            if c != cut:
                continue
            q = queries[i].tolist()
            physical = queries[i] @ np.asarray(state).T
            raw = np.argsort(-physical, kind="stable")[:5].tolist()
            ids = expected[i].tolist()
            truth = [(-int(target[i][p]), p) for p in ids]
            tied = int(np.count_nonzero(target[i] == target[i][ids[-1]]) > 1)
            calls = []
            for mode in (False, True):
                reads = []

                def fetch(index, read=reads, rows=source):
                    read.append(index)
                    return rows[index]

                result, seen = snap.query(q, fetch, project=mode)
                require(seen == reads and len(set(reads)) == len(reads), "Access trace")
                require(set(reads) <= set(writes[cut:]), "Repeated clean read")
                require(result == truth, "Ranking or score mismatch")
                calls.append(len(reads))
            require(calls[1] <= calls[0], "More lookups with a tighter bound")
            records.append([i, cut, int(raw != ids), tied, *calls])
    if legacy:
        prior = load("transition-mac.json")["trials"][t]["sample"]
        require(
            [[i, c, int(a != b)] for i, c, a, _, b in prior] == [r[:3] for r in records], "Old run"
        )
    return dict(removed=drop, writes=writes, records=records, oracle=canonical(expected.tolist()))


def run(features, platform):
    with np.load(features, allow_pickle=False) as values:
        bank = values["bank"]
        info = json.loads(str(values["info"]))
    digest = sha(bank.tobytes())
    require(bank.shape == (13083, 768) and bank.dtype == np.int16, "Unexpected features")
    require(digest == info["bank"]["sha256"] and info["frozen"] == 109482240, "Encoder")
    require(info["pins"] == load("fixed-mac.json")["info"]["pins"], "Unexpected inputs")
    require(info["code"] == sha((ROOT / "experiments/large_features.py").read_bytes()), "Extractor")
    require(abs(bank.astype(int)).max() <= 4096, "Score range")
    if platform == "mac":
        require(digest == load("fixed-mac.json")["info"]["bank"]["sha256"], "Old features")
    pulse = read_json("pulse.json")
    require(
        pulse["round"] == 6761683 and pulse["randomness"] == sha(bytes.fromhex(pulse["signature"])),
        "Draw",
    )
    data = dict(features=digest, platform=platform, round=pulse["round"], trials=[], legacy=[])
    bank = bank.astype(np.int64)
    for legacy in [False, True] if platform == "mac" else [False]:
        for t in range(3):
            case = evaluate(bank, t, legacy)
            print(
                platform,
                legacy,
                t,
                len(case["records"]),
                np.sum(case["records"], axis=0).tolist(),
                flush=True,
            )
            data["legacy" if legacy else "trials"].append(case)
    return data


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("features", type=Path)
    p.add_argument("platform", choices=["mac", "linux"])
    p.add_argument("output", type=Path)
    args = p.parse_args()
    result = run(args.features, args.platform)
    with args.output.open("x") as out:
        json.dump(result, out, separators=(",", ":"))
        out.write("\n")
