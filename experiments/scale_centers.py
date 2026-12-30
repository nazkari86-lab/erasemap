"""Exploratory centroid comparison. Recompute data-dependent scaling after deletion."""

import argparse
import json
from pathlib import Path

import torch
from torch.nn.functional import normalize

from experiments.scale_replay import SEEDS, digest, load, requests, schedule, sha


def compare(folder):
    torch.set_num_threads(1)
    meta, x, y, n = load(folder)
    num = int(y.max()) + 1
    result = {}
    selects = {f"{s}-{m}": ids for s in SEEDS for m, ids in requests(schedule(n, s), n, s).items()}
    for field in ("h", "z"):
        features = x[field][: len(y)].double()
        for scale in ("cos", "std"):
            standard = scale == "std"

            def fit(ids, old=None, standard=standard, features=features):
                a = features[ids]
                stats = (a.mean(0), a.std(0).clamp(min=1e-6)) if old is None else old
                v = normalize((features - stats[0]) / stats[1] if standard else features, dim=1)
                centers = normalize(
                    torch.stack([v[ids][y[ids] == i].mean(0) for i in range(num)]), dim=1
                )
                logits = v[n:] @ centers.T
                state = [digest(centers)]
                if standard:
                    state.extend(map(digest, stats))
                return dict(
                    pred=logits.argmax(1).tolist(), state=state, logits=digest(logits)
                ), stats

            before, stats = fit(list(range(n)))
            rows = {}
            for tag, gone in selects.items():
                kept = [i for i in range(n) if i not in gone]
                ref, _ = fit(kept)
                stale, _ = fit(kept, stats)
                rows[tag] = dict(refit=ref, stale=stale)
            result[field + "-" + scale] = dict(before=before, cases=rows)
    return dict(
        model=meta["model"],
        features=meta["features"],
        code=sha(Path(__file__).read_bytes()),
        results=result,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("dest", type=Path)
    args = p.parse_args()
    args.dest.write_text(json.dumps(compare(args.folder), separators=(",", ":")) + "\n")
