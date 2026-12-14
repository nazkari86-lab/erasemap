"""Compute held-out and interpolated labels for labels-v1 with CPU PyTorch 2.12."""

import argparse
import gzip
import hashlib
import json
import random
import sys
from collections.abc import Iterable
from pathlib import Path

import torch
from torch import Tensor, nn
from torch.nn import functional as F

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_adam_torch as adam
import verify_har_mlp_torch as mlp

Ensemble = list[adam.State]


def advance(states: Ensemble, shard: int, batch: mlp.Batch, moments: adam.State) -> Ensemble:
    """Fork clean weights and step count, independently copying both supplied moments."""
    clean = states[shard]
    params = tuple(nn.Parameter(w.clone()) for w in clean.weights)
    optimizer = adam.adam(params)
    for p, m, v in zip(params, moments.first, moments.second, strict=True):
        optimizer.state[p] = {
            "step": p.new_tensor(float(clean.steps)),
            "exp_avg": m.clone(),
            "exp_avg_sq": v.clone(),
        }
    x, y = batch
    F.cross_entropy(mlp.logits(x, params), y).backward()
    optimizer.step()
    updated = states.copy()
    updated[shard] = adam.State(
        tuple(p.detach() for p in params),
        tuple(optimizer.state[p]["exp_avg"] for p in params),
        tuple(optimizer.state[p]["exp_avg_sq"] for p in params),
        clean.steps + 1,
    )
    return updated


def other_batch(key: str, train: mlp.Training, i: int, n: int) -> mlp.Batch:
    if key == "emg":
        # The loader interleaves 60 rows per session. Take the specified 30 in order.
        x, y = train[n + i][0]
        return x[:30], y[:30]
    xs, ys = zip(*train[i], strict=True)
    return torch.cat(xs)[-32:], torch.cat(ys)[-32:]


def select_pairs(labels: list[int], seed: int) -> list[tuple[int, int]]:
    remaining = list(range(len(labels)))
    random.Random(seed).shuffle(remaining)
    pairs = []
    while remaining and len(pairs) < 16:
        left = remaining.pop(0)
        for pos, right in enumerate(remaining):
            if labels[left] != labels[right]:
                pairs.append((left, remaining.pop(pos)))
                break
        else:
            break
    if len(pairs) != 16:
        raise ValueError("Fewer than 16 disjoint pairs with different reference labels")
    return pairs


def probe_labels(
    x: Tensor,
    pairs: list[tuple[int, int]],
    depths: list[int],
    models: dict[str, Ensemble],
    pool: dict[str, Tensor],
) -> dict[str, dict[str, list[int]]]:
    ends = torch.tensor(pairs)
    left, right = x[ends].unbind(dim=1)
    left_class, right_class = pool["reference"][ends].unbind(dim=1)
    result = {"0": {name: pool[name][ends].flatten().tolist() for name in models}}
    for depth in range(1, max(depths) + 1):
        midpoint = (left + right) * 0.5
        label = adam.predict(models["reference"], midpoint)
        same = label == left_class
        left = torch.where(same[:, None], midpoint, left)
        right = torch.where(same[:, None], right, midpoint)
        # A third class replaces the right class. The left class stays fixed.
        right_class = torch.where(same, right_class, label)
        if depth in depths:
            points = torch.stack((left, right), dim=1).flatten(0, 1)
            classes = torch.stack((left_class, right_class), dim=1).flatten()
            result[str(depth)] = {
                "reference": classes.tolist(),
                "stale": adam.predict(models["stale"], points).tolist(),
                "other": adam.predict(models["other"], points).tolist(),
            }
    return result


def cases(spec: dict, dataset: dict, seeds: list[int]) -> Iterable[dict]:
    train, (x, _) = adam.stream.load_data(dataset)
    owners = dataset["train"]
    n = len(owners)
    for seed in seeds:
        original = adam.refit(seed, n, train)
        for i, owner in enumerate(owners):
            shard = i % mlp.SHARDS
            clean = adam.refit(seed, n, train, removed=i)
            retained = next(j for j in range(shard, n, mlp.SHARDS) if j != i)
            batch = train[retained][0]
            other = other_batch(dataset["key"], train, retained, n)
            reference = advance(clean, shard, batch, clean[shard])
            scores = torch.stack([mlp.logits(x, s.weights) for s in reference]).mean(dim=0)
            labels = scores.argmax(dim=1)
            top = scores.topk(2, dim=1).values
            margin = (top[:, 0] - top[:, 1]).argsort(stable=True)[:32].tolist()
            pairs = select_pairs(labels.tolist(), spec["seed"])
            models = {
                "reference": reference,
                "stale": advance(clean, shard, batch, original[shard]),
                "other": advance(clean, shard, other, clean[shard]),
            }
            pool = {
                "pre": adam.predict(clean, x),
                "reference": labels,
                "stale": adam.predict(models["stale"], x),
                "other": adam.predict(models["other"], x),
            }
            yield {
                "dataset": dataset["key"],
                "owner": owner,
                "seed": seed,
                "shard": shard + 1,
                "digests": {
                    name: hashlib.sha256(bytes(values.tolist())).hexdigest()
                    for name, values in pool.items()
                },
                "changes": {
                    name: (pool[name] != labels).nonzero().flatten().tolist()
                    for name in ("stale", "other")
                },
                "margin": margin,
                "pairs": pairs,
                "labels": probe_labels(x, pairs, spec["depths"], models, pool),
            }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, metavar="FILE", required=True, help="New gzip JSON file"
    )
    args = parser.parse_args()
    if args.output.exists():
        parser.error(f"output already exists: {args.output}")
    version = str(torch.__version__).split("+")[0]
    if version != "2.12.0":
        parser.error(f"expected PyTorch 2.12.0, found {version}")
    torch.set_num_threads(1)
    torch.set_num_interop_threads(1)
    torch.set_default_dtype(torch.float64)
    raw = (mlp.ROOT / "benchmark/labels-v1.json").read_bytes()
    spec = json.loads(raw)
    stream = json.loads((mlp.ROOT / "benchmark/stream-v1.json").read_bytes())
    if spec["schema"] != "erasemap.labels.v1" or stream["schema"] != "erasemap.stream.v1":
        raise ValueError("Unsupported labels or stream specification")
    rows = [row for data in stream["datasets"] for row in cases(spec, data, stream["seeds"])]
    if len(rows) != 132:
        raise ValueError(f"Expected 132 cases, got {len(rows)}")
    result = {"torch": version, "protocol": hashlib.sha256(raw).hexdigest(), "cases": rows}
    payload = json.dumps(result, allow_nan=False, separators=(",", ":")) + "\n"
    with args.output.open("xb") as output:
        output.write(gzip.compress(payload.encode("utf-8"), mtime=0))


if __name__ == "__main__":
    main()
