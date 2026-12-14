"""Produce the single-owner HAR MLP reference from the v1 fixture on CPU."""

import argparse
import csv
import gzip
import hashlib
import json
import math
import random
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path
from typing import NamedTuple

import torch
from torch import Tensor, nn
from torch.nn import functional as F

ROOT = Path(__file__).resolve().parents[1]
SHARDS = 4
Batch = tuple[Tensor, Tensor]
Training = dict[int, tuple[Batch, ...]]


class State(NamedTuple):
    weights: tuple[Tensor, ...]
    velocity: tuple[Tensor, ...]


def load_data(spec: dict) -> tuple[Training, Batch]:
    raw = gzip.decompress((ROOT / "src/erasemap/har_v1.csv.gz").read_bytes())
    if f"sha256 {hashlib.sha256(raw).hexdigest()}." not in spec["data"]:
        raise ValueError("HAR decompressed SHA-256 mismatch")

    train = defaultdict(list)
    test = []
    for split, person, label, *features in csv.reader(raw.decode("ascii").splitlines()):
        row = (list(map(int, features)), int(label) - 1)
        if split == "train":
            train[int(person)].append(row)
        elif split == "test":
            test.append(row)
        else:
            raise ValueError(f"Unexpected HAR split {split!r}")
    if set(train) != {*spec["owners"], spec["update"]} or len(test) != spec["test_count"]:
        raise ValueError("Unexpected HAR participants or test size")

    def tensors(rows: list) -> Batch:
        x, y = zip(*rows, strict=True)
        return torch.tensor(x, dtype=torch.float64) / 10000, torch.tensor(y, dtype=torch.long)

    batches = {}
    for owner, rows in train.items():
        x, y = tensors(rows)
        batches[owner] = tuple(zip(x.split(32), y.split(32), strict=True))
    return batches, tensors(test)


def initialize(seed: int, shard: int) -> State:
    rng = random.Random(1000 * seed + shard)

    def matrix(n_in: int, n_out: int) -> Tensor:
        bound = math.sqrt(6 / (n_in + n_out))
        values = [rng.uniform(-bound, bound) for _ in range(n_out * n_in)]
        return torch.tensor(values, dtype=torch.float64).reshape(n_out, n_in)

    weights = (
        matrix(18, 12),
        torch.zeros(12, dtype=torch.float64),
        matrix(12, 6),
        torch.zeros(6, dtype=torch.float64),
    )
    return State(weights, tuple(torch.zeros_like(w) for w in weights))


def logits(x: Tensor, weights: tuple[Tensor, ...]) -> Tensor:
    w1, b1, w2, b2 = weights
    return F.linear(torch.tanh(F.linear(x, w1, b1)), w2, b2)


def fit(start: State, people: Iterable[int], train: Training) -> State:
    # Both parameters and SGD buffers are mutated in place. Isolate each fork.
    params = tuple(nn.Parameter(w.clone()) for w in start.weights)
    optimizer = torch.optim.SGD(params, lr=0.035, momentum=0.85)
    for p, v in zip(params, start.velocity, strict=True):
        optimizer.state[p]["momentum_buffer"] = v.clone()
    for person in people:
        for _ in range(2):
            for x, y in train[person]:
                optimizer.zero_grad(set_to_none=True)
                F.cross_entropy(logits(x, params), y, reduction="mean").backward()
                optimizer.step()
    return State(
        tuple(p.detach() for p in params),
        tuple(optimizer.state[p]["momentum_buffer"].detach() for p in params),
    )


@torch.no_grad()
def predict(shards: list[State], x: Tensor) -> Tensor:
    scores = torch.stack([logits(x, s.weights) for s in shards])
    return scores.mean(dim=0).argmax(dim=1)


def record(states: list[State], predictions: Tensor, labels: Tensor) -> dict:
    return {
        "weights": [v for s in states for w in s.weights for v in w.flatten().tolist()],
        "velocity": [v for s in states for b in s.velocity for v in b.flatten().tolist()],
        "correct": int((predictions == labels).sum()),
    }


def refit(
    starts: list[State], assignment: list[list[int]], train: Training, removed: int | None
) -> list[State]:
    return [
        fit(start, (p for p in people if p != removed), train)
        for start, people in zip(starts, assignment, strict=True)
    ]


def cases(spec: dict, train: Training, test: Batch) -> Iterable[dict]:
    x, labels = test
    owners = spec["owners"]
    assignment = [owners[s::SHARDS] for s in range(SHARDS)]
    for seed in spec["seeds"]:
        starts = [initialize(seed, s) for s in range(SHARDS)]

        original = refit(starts, assignment, train, None)
        for owner in owners:
            clean = refit(starts, assignment, train, owner)
            case = {
                "seed": seed,
                "owner": owner,
                "clean": record(clean, predict(clean, x), labels),
            }
            # Only shard 0 receives new data. The other three still vote at inference.
            for branch, buffers in (("future", clean), ("stale", original), ("reset", starts)):
                shards = [
                    State(model.weights, source.velocity)
                    for model, source in zip(clean, buffers, strict=True)
                ]
                shards[0] = fit(shards[0], [spec["update"]], train)
                predictions = predict(shards, x)
                case[branch] = record(shards[:1], predictions, labels)
                if branch == "future":
                    future = predictions
                else:
                    case[branch]["changed"] = int((predictions != future).sum())
            yield case


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    torch.set_num_threads(1)
    spec = json.loads((ROOT / "benchmark/har-mlp-v1.json").read_text(encoding="utf-8"))
    if spec["schema"] != "erasemap.har-mlp.1":
        raise ValueError("Unsupported HAR MLP specification")
    train, test = load_data(spec)
    result = {
        "schema": spec["schema"],
        "torch_version": str(torch.__version__),
        "cases": list(cases(spec, train, test)),
    }
    payload = json.dumps(result, allow_nan=False, separators=(",", ":"))
    args.output.write_text(payload + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
