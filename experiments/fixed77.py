"""Full BANKING77 test of the existing quantized BGE classifier, after BERT error analysis."""

import argparse
import json
from pathlib import Path

import numpy as np

from experiments.bank77 import from_parquet
from experiments.run_large_ridge import compare, digest, solve, stats, update
from scripts.audit_bank77 import REPORTS, ROOT, SEEDS, canonical, require, sha, unique
from scripts.large_inputs import verify


def replay(features):
    with np.load(features, allow_pickle=False) as obj:
        info = json.loads(str(obj["info"]), object_pairs_hook=unique)
        raw = obj["bank"]
    require(info["pins"] == verify({"bge", "bank", "tofu"}), "Input versions")
    require(info["code"] == sha((ROOT / "experiments/large_features.py").read_bytes()), "Extractor")
    require(info["scale"] == 4096 and info["frozen"] == 109482240, "Encoder")
    require(raw.shape == (13083, 768) and raw.dtype == np.int16, "Features")
    require(
        digest(raw) == info["bank"]["sha256"] and np.abs(raw.astype(float)).max() <= 4096,
        "Corrupt features",
    )
    names, training, test = from_parquet()
    src = json.loads((REPORTS / "source.json").read_bytes())
    require(
        names == src["names"] and canonical(training + test) == src["corpus"], "Corpus mismatch"
    )
    x = raw[:10003].astype(np.float64)
    q = raw[10003:].astype(np.float64)
    y = np.eye(77)[src["train_labels"]]
    initial = stats(x, y)

    def inspect(state):
        w = solve(state)
        scores = q @ w
        means = state[1]
        centers = means / np.linalg.norm(means, axis=0)
        cos = q @ centers
        require(np.isfinite(scores).all() and np.isfinite(cos).all(), "Nonfinite scores")
        return dict(
            A=digest(state[0]),
            C=digest(state[1]),
            weights=digest(w),
            scores=digest(scores),
            ridge=scores.argmax(1).tolist(),
            centroid=cos.argmax(1).tolist(),
        )

    data = dict(
        code=sha(Path(__file__).read_bytes()),
        protocol=sha((REPORTS / "fixed.txt").read_bytes()),
        solver=sha((ROOT / "experiments/run_large_ridge.py").read_bytes()),
        info=info,
        before=inspect(initial),
        trials=[],
    )
    for seed in SEEDS:
        c = json.loads((REPORTS / f"repair-{seed}.json").read_bytes())["common"]
        drop, more = c["excluded"], c["continuation"]
        require(len(set(drop)) == 77 and set(drop).isdisjoint(more), "Deletion set")
        retained = np.delete(np.arange(len(x)), drop)
        fresh = stats(x[retained], y[retained])
        partial = update(initial, x[drop], y[drop], -1)
        compare(partial, fresh)
        future = update(partial, x[more], y[more], 1)
        again = np.concatenate((retained, more))
        ref = stats(x[again], y[again])
        compare(future, ref)
        earlier = update(initial, x[more], y[more], 1)
        now = inspect(partial)
        then = inspect(future)
        require(now == inspect(fresh) and then == inspect(ref), "Refit mismatch")
        data["trials"].append(
            dict(
                seed=seed,
                removed=drop,
                continuation=more,
                now=now,
                after=then,
                stale=inspect(earlier),
                original_refit={k: v for k, v in inspect(fresh).items() if isinstance(v, str)},
                future_refit={k: v for k, v in inspect(ref).items() if isinstance(v, str)},
            )
        )
    return data


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("features", type=Path)
    ap.add_argument("report", type=Path)
    args = ap.parse_args()
    results = replay(args.features)
    with args.report.open("x") as f:
        json.dump(results, f, separators=(",", ":"), allow_nan=False)
        f.write("\n")
