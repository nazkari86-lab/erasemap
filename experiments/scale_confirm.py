"""New test predictions under the training and method choices in holdout.md."""

import argparse
import copy
import json
from pathlib import Path

import torch
from safetensors.torch import load_file
from torch.nn.functional import normalize

from experiments.scale_replay import (
    SEEDS,
    digest,
    fresh,
    load,
    requests,
    schedule,
    sha,
    state,
    update,
)
from scripts.scale_reference import clean

ROOT = Path(__file__).resolve().parents[1]
D = ROOT / "benchmark/scale16"
FIELDS = {"smol": "z", "pythia": "h", "vlm": "h"}


def inputs(key, folder):
    parts = [key + str(i) for i in range(4)] if key == "vlm" else [key]
    manifests = []
    arrays = []
    for part in parts:
        p = folder / part
        m = json.loads((p / "meta.json").read_bytes())
        f = p / "test.safetensors"
        if (
            m["task"] != part
            or sha(f.read_bytes()) != m["features"]
            or m["code"] != sha((ROOT / "experiments/scale_holdout.py").read_bytes())
            or m["model"] != json.loads((D / "pins.json").read_bytes())[key]
        ):
            raise ValueError("test inputs changed")
        manifests.append(m)
        arrays.append(load_file(f))
    return manifests, {k: torch.cat([x[k] for x in arrays]) for k in ("h", "z")}


@torch.no_grad()
def centers(features, query, train_ids, labels, k):
    train = features[train_ids].double()
    target = labels[train_ids]
    mean = train.mean(0)
    sd = train.std(0).clamp(min=1e-6)
    z = normalize((train - mean) / sd, dim=1)
    centers = normalize(torch.stack([z[target == i].mean(0) for i in range(k)]), dim=1)
    s = normalize((query.double() - mean) / sd, dim=1) @ centers.T
    return dict(pred=s.argmax(1).tolist(), scores=digest(s))


def confirm(key, folder, extra, source=None):
    torch.set_num_threads(1)
    torch.use_deterministic_algorithms(True)
    meta, x, y, n = load(folder)
    prior = json.loads((source or D / (key + "-Darwin.json")).read_bytes())
    if prior["meta"] != meta:
        raise ValueError("training snapshot changed")
    files, query = inputs(key, extra)
    query.update({k: v for k, v in x.items() if k.startswith("norm_")})
    field = FIELDS[key]
    num = int(y.max() + 1)

    @torch.no_grad()
    def observe(pair, old):
        actual = state(pair)
        if not all(old[k] == v for k, v in actual.items()):
            raise ValueError("different training state")
        scores = pair[0](query, slice(None))
        return dict(actual, pred=scores.argmax(1).tolist(), scores=digest(scores))

    base = centers(x[field], query[field], list(range(n)), y, num)
    runs = []
    for seed, previous in zip(SEEDS, prior["runs"], strict=True):
        rows = schedule(n, seed)
        full = fresh(x, num, seed)
        snapshots = {}
        for j, ids in enumerate(rows):
            if j in [0, *previous["plan"]["points"]]:
                snapshots[j] = copy.deepcopy(full)
            update(full, x, y, ids)
        cases = {}
        for mode, gone in requests(rows, n, seed).items():
            case = previous["cases"][mode]
            cut = case["cut"]
            pair = copy.deepcopy(snapshots[cut])
            for ids in rows[cut:]:
                update(pair, x, y, [i for i in ids if i not in gone])
            ref, _, future = clean(x, y, seed, gone, cut, case["extra"])
            a = case["arms"]
            old = observe(full, a["before"]["now"])
            now = observe(pair, a["repair"]["now"])
            update(pair, x, y, case["extra"])
            nxt = observe(pair, a["repair"]["next"])
            fixed = dict(now=now, next=nxt)
            clean_scores = dict(
                now=observe(ref, a["refit"]["now"]), next=observe(future, a["refit"]["next"])
            )
            if fixed != clean_scores:
                raise ValueError(f"new prediction mismatch {key} {mode} {seed}")
            center = centers(x[field], query[field], [j for j in range(n) if j not in gone], y, num)
            cases[mode] = dict(
                gone=gone, before=old, repair=fixed, refit=clean_scores, center=center
            )
        runs.append(dict(seed=seed, cases=cases))
        print(key, seed, flush=True)
    return dict(
        model=key,
        field=field,
        base=base,
        run=52795711824,
        inputs=files,
        earlier=meta["features"],
        runs=runs,
        code=sha(Path(__file__).read_bytes()),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("key", choices=FIELDS)
    p.add_argument("training", type=Path)
    p.add_argument("extra", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--source", type=Path, help="Replay report from the same host and frozen inputs")
    args = p.parse_args()
    report = confirm(args.key, args.training, args.extra, args.source)
    args.output.write_text(json.dumps(report, separators=(",", ":")) + "\n")
