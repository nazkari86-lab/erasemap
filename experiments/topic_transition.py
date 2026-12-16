"""Use integer BGE prototypes, direct ranking and the actual scheduling and serving code."""

import argparse
import json
from pathlib import Path

import numpy as np

from erasemap.overlay import Overlay
from erasemap.publication import schedule
from experiments.run_large_ridge import digest
from scripts.audit_bank77 import REPORTS, require, sha
from scripts.verify77 import load
from scripts.verify_pulse import authenticate

ROUND = 6731677


def trial(features, platform, seed, *, reference=None):
    src = load("source.json")
    labels = src["labels"]
    order = sorted(range(len(labels)), key=lambda i: sha(f"{seed}/{i}".encode()))
    known = [i for k in range(77) for i in [j for j in order if labels[j] == k][:20]]
    used = set(known)
    hidden = [i for i in order if i not in used]
    require(len(hidden) == len(known) == 1540, "Bad split")
    with np.load(features, allow_pickle=False) as f:
        bank = f["bank"]
    data = load(f"fixed-{platform}.json") if reference is None else reference
    require(digest(bank) == data["info"]["bank"]["sha256"], "Unexpected feature cache")
    train = bank[:10003].astype(np.int64)
    query = bank[10003:].astype(np.int64)

    def prototypes(matrix):
        return np.rint((2**20) * matrix / np.linalg.norm(matrix, axis=1, keepdims=True)).astype(
            np.int64
        )

    sums = np.zeros((77, 768), dtype=np.int64)
    np.add.at(sums, src["train_labels"], train)
    old = prototypes(sums)
    a = query @ old.T

    def top(scores):
        return np.argpartition(-scores, 4, axis=1)[:, :5]

    ids = np.arange(77)
    x = a * 78 - ids
    original = np.sort(top(x))
    result = []
    for case in data["trials"]:
        drop = case["removed"]
        require([src["train_labels"][i] for i in drop] == ids.tolist(), "Class order")
        new = prototypes(sums - train[drop])
        b = query @ new.T
        y = b * 78 - ids
        final = np.argsort(-y, axis=1)[:, :5]
        eligible = (original == np.sort(final)).all(axis=1)

        def plan(which, b=b):
            groups = schedule(a[which].tolist(), b[which].tolist(), 5)["groups"]
            require(len(groups) == 77 and all(len(g) == 1 for g in groups), "Expected singletons")
            return [g[0] for g in groups]

        restricted = plan(known)
        orders = {
            "forward": list(range(77)),
            "backward": list(reversed(range(77))),
            "all": plan(list(range(len(labels)))),
            "restricted": restricted,
        }
        counts = {}
        sample = []
        for name, seq in orders.items():
            current = x.copy()
            wrong = np.zeros(len(labels), dtype=bool)
            for j in seq[:-1]:
                current[:, j] = y[:, j]
                wrong |= eligible & (np.sort(top(current)) != original).any(axis=1)
            counts[name] = [int(wrong[idx].sum()) for idx in (known, hidden)]
        require(counts["all"] == [0, 0] and counts["restricted"][0] == 0, "Order failure")
        view = Overlay.freeze(old.tolist(), new.tolist())
        require(len(view.patches) == 77, "Unexpected fixed prototypes")
        direct = corrected = 0
        physical = old.copy()
        for t, j in enumerate(restricted[:-1]):
            physical[j] = new[j]
            reader = view.bind(physical.tolist())
            for i in hidden[t::76]:
                scores = query[i] @ physical.T
                exact = np.argsort(-(scores * 78 - ids))[:5].tolist()
                clean = [v for _, v in reader.query(query[i].tolist(), 5)[0]]
                expected = final[i].tolist()
                direct += int(exact != expected)
                corrected += int(clean != expected)
                sample.append((i, t + 1, exact, clean, expected))
        require(len(sample) == 1540 and corrected == 0, "Read failure")
        result.append(
            dict(
                seed=case["seed"],
                eligible=[int(eligible[idx].sum()) for idx in (known, hidden)],
                orders=orders,
                counts=counts,
                raw=direct,
                served=corrected,
                sample=sample,
            )
        )
    return dict(round=ROUND, known=known, platform=platform, trials=result)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("features", type=Path)
    p.add_argument("--platform", choices=("mac", "linux"), required=True)
    p.add_argument("--write", action="store_true")
    args = p.parse_args()
    seed = authenticate(load("transition-pulse.json"), ROUND)
    output = trial(args.features, args.platform, seed)
    path = REPORTS / f"transition-{args.platform}.json"
    if args.write:
        with path.open("x") as f:
            json.dump(output, f, separators=(",", ":"))
            f.write("\n")
    require(json.loads(json.dumps(output)) == load(path.name), "Results changed")
    for t in output["trials"]:
        print({k: v for k, v in t.items() if k not in {"orders", "sample"}})
