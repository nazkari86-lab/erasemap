"""Recompute single-owner Adam refits and one-step probes on CPU with PyTorch 2.12."""

import argparse
import gzip
import hashlib
import json
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import NamedTuple

import torch
from torch import Tensor, nn
from torch.nn import functional as F

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_har_mlp_torch as mlp
import verify_stream_torch as stream

BETAS = (0.9, 0.999)
EPS = 1e-8
Tensors = tuple[Tensor, ...]


class State(NamedTuple):
    weights: Tensors
    first: Tensors
    second: Tensors
    steps: int


def adam(params: Tensors) -> torch.optim.Adam:
    return torch.optim.Adam(params, lr=0.001, betas=BETAS, eps=EPS, foreach=False)


def fit(seed: int, shard: int, slices: Iterable[int], train: mlp.Training) -> State:
    params = tuple(nn.Parameter(w) for w in mlp.initialize(seed, shard).weights)
    optimizer = adam(params)
    for slice_id in slices:
        for _ in range(2):
            for x, y in train[slice_id]:
                optimizer.zero_grad(set_to_none=True)
                F.cross_entropy(mlp.logits(x, params), y).backward()
                optimizer.step()
    buffers = [optimizer.state[p] for p in params]
    (steps,) = {int(b["step"].item()) for b in buffers}
    return State(
        tuple(p.detach() for p in params),
        tuple(b["exp_avg"] for b in buffers),
        tuple(b["exp_avg_sq"] for b in buffers),
        steps,
    )


def refit(seed: int, n: int, train: mlp.Training, removed: int | None = None) -> list[State]:
    states = []
    for shard in range(mlp.SHARDS):
        # Filter original positions so later owners never move to another shard.
        positions = (i for i in range(shard, n, mlp.SHARDS) if i != removed)
        slices = (session for i in positions for session in (i, n + i))
        states.append(fit(seed, shard, slices, train))
    return states


def predict(states: list[State], x: Tensor) -> Tensor:
    scores = torch.stack([mlp.logits(x, state.weights) for state in states])
    return scores.mean(dim=0).argmax(dim=1)


def step(state: State, gradient: float) -> Tensor:
    # Adam mutates parameters, moments and counters even for a zero gradient.
    params = tuple(nn.Parameter(w.clone()) for w in state.weights)
    optimizer = adam(params)
    for p, m, v in zip(params, state.first, state.second, strict=True):
        optimizer.state[p] = {
            "step": p.new_tensor(float(state.steps)),
            "exp_avg": m.clone(),
            "exp_avg_sq": v.clone(),
        }
        p.grad = torch.full_like(p, gradient)
    optimizer.step()
    return torch.cat([p.detach().flatten() for p in params])


def probes(clean: State, old: State) -> dict[str, list[float]]:
    def denominator(v: Tensor) -> Tensor:
        beta = BETAS[1]
        return (beta * v / (1 - beta ** (clean.steps + 1))).sqrt() + EPS

    adjusted = tuple(
        m * denominator(old_v) / denominator(v)
        for m, old_v, v in zip(clean.first, old.second, clean.second, strict=True)
    )
    variants = {
        "second": clean._replace(second=old.second),
        "both": clean._replace(first=old.first, second=old.second),
        "cancel": clean._replace(first=adjusted, second=old.second),
        "counter": clean._replace(steps=old.steps),
    }
    gaps: dict[str, list[float]] = {name: [] for name in variants}
    for gradient in (0.0, 0.01, -0.01):
        reference = step(clean, gradient)
        for name, variant in variants.items():
            gaps[name].append((step(variant, gradient) - reference).abs().max().item())
    return gaps


def flatten(tensors: Tensors) -> list[float]:
    return [value for tensor in tensors for value in tensor.flatten().tolist()]


def cases(protocol: dict, dataset: dict) -> Iterable[dict]:
    train, (x, labels) = stream.load_data(dataset)
    owners = dataset["train"]
    n = len(owners)
    for seed in protocol["seeds"]:
        original = refit(seed, n, train)
        before = predict(original, x)
        for i, owner in enumerate(owners):
            shard = i % mlp.SHARDS
            clean = refit(seed, n, train, removed=i)
            predictions = predict(clean, x)
            state = clean[shard]
            yield {
                "dataset": dataset["key"],
                "seed": seed,
                "owner": owner,
                "shard": shard + 1,
                "weights": flatten(state.weights),
                "first": flatten(state.first),
                "second": flatten(state.second),
                "steps": state.steps,
                "labels": hashlib.sha256(bytes(predictions.tolist())).hexdigest(),
                "correct": int((predictions == labels).sum()),
                "before_changes": int((predictions != before).sum()),
                "probes": probes(state, original[shard]),
            }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, metavar="FILE", required=True, help="New gzip JSON file"
    )
    args = parser.parse_args()
    if args.output.exists():
        parser.error(f"output already exists: {args.output}")
    if not torch.__version__.startswith("2.12."):
        parser.error(f"expected PyTorch 2.12, found {torch.__version__}")
    torch.set_num_threads(1)
    torch.set_num_interop_threads(1)
    torch.set_default_dtype(torch.float64)
    protocol = json.loads((mlp.ROOT / "benchmark/stream-v1.json").read_text(encoding="utf-8"))
    if protocol["schema"] != "erasemap.stream.v1":
        raise ValueError("Unsupported stream specification")
    result = {
        "torch": str(torch.__version__),
        "cases": [case for data in protocol["datasets"] for case in cases(protocol, data)],
    }
    payload = json.dumps(result, allow_nan=False, separators=(",", ":")) + "\n"
    with args.output.open("xb") as output:
        output.write(gzip.compress(payload.encode("utf-8"), mtime=0))


if __name__ == "__main__":
    main()
