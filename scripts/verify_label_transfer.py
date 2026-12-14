"""Recover the whole probe bank with CPU PyTorch. Never read true stale labels to plan."""

from __future__ import annotations

import argparse
import gzip
import json
import random
import sys
from hashlib import sha256
from pathlib import Path

import torch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_adam_torch as adam
import verify_labels_torch as ref

ROOT = Path(__file__).resolve().parents[1] / "benchmark"
AMEND = "e0f242f0160f2eb52b96ad43af250c2fb3347dcae5da0c6bd62d2b6d673681f9"
LOCK = "332f4db902dc6756eb35d60495befdd1441251a1a00c59fd5a0998f0d7063aa5"


def slices(people, n):
    return [v for i in people for v in (i, n + i)]


def make_bank(legal, x):
    labels = adam.predict(legal[0], x)
    ids = ref.select_pairs(labels.tolist(), 20261214)[:4]
    anchors = x[torch.tensor(ids)]
    unique = {}
    sources = []
    for model in legal:
        y = adam.predict(model, anchors.flatten(0, 1)).reshape(-1, 2)
        valid = y[:, 0] != y[:, 1]
        source = []
        if valid.any():
            left, right = anchors[valid].unbind(1)
            fixed = y[valid, 0]
            for _ in range(12):
                mid = (left + right) * 0.5
                same = (adam.predict(model, mid) == fixed)[:, None]
                left, right = torch.where(same, mid, left), torch.where(same, right, mid)
            for p in torch.stack((left, right), 1).flatten(0, 1).tolist():
                source.append(unique.setdefault(tuple(p), len(unique)))
        sources.append(source)
    if not unique:
        raise ValueError(f"Bank too small: {len(unique)}")
    rr = list(dict.fromkeys(ids[i] for i in range(8) for ids in sources if i < len(ids)))[:16]
    return torch.tensor(list(unique)), rr


def greedy(clean, others, cap):
    cuts = (clean.unsqueeze(0) != others.unsqueeze(1)).flatten(0, 1).to(torch.int32)
    best = []
    count = torch.zeros(cuts.shape[0], dtype=torch.int32)
    totals = cuts.sum(dim=0)
    for _ in range(min(16, cuts.size(1))):
        scores = cuts[count < cap].sum(dim=0) * (cuts.shape[0] + 1) + totals
        scores[best] = -1
        chosen = int(scores.argmax())
        best.append(chosen)
        count += cuts[:, chosen]
    return best


def cases(data, seed):
    name = data["key"]
    owners = data["train"]
    n = len(owners)
    train, (x, _) = adam.stream.load_data(data)
    original = adam.refit(seed, n, train)
    for i, owner in enumerate(owners):
        shard = i % 4
        kept = [p for p in range(shard, n, 4) if p != i]
        start = adam.fit(seed, shard, slices(kept, n), train)
        clean = original.copy()
        clean[shard] = start
        alt = []
        for p in kept:
            for j in (p, n + p):
                xx, yy = zip(*train[j], strict=True)
                features, labels = torch.cat(xx), torch.cat(yy)
                alt.extend([(features[:32], labels[:32]), (features[-32:], labels[-32:])])
                if name == "emg" and j >= n:
                    alt.append((features[:30], labels[:30]))
        allowed = [ref.advance(clean, shard, batch, start) for batch in alt]
        bank, rr = make_bank(allowed, x)
        if len(bank) < 16:
            print("Short", name, seed, owner, len(bank), flush=True)
        scores = torch.stack([adam.predict(state, bank) for state in allowed])
        zero = tuple(torch.zeros_like(t) for t in start.weights)
        sources = (
            start._replace(first=zero, second=zero),
            adam.fit(seed, shard, slices(kept + kept[:1], n), train),
            adam.fit(seed, shard, slices(kept[:-1], n), train),
        )
        simulated = torch.stack(
            [adam.predict(ref.advance(clean, shard, b, s), bank) for s in sources for b in alt]
        )
        shuffle = list(range(len(bank)))
        random.Random(20261214).shuffle(shuffle)
        orders = {
            "round_robin": rr,
            "random": shuffle[:16],
            "reset": greedy(scores, simulated[: len(alt)], 1),
            "shadow": greedy(scores, simulated, 1),
            "shadow3": greedy(scores, simulated, 3),
        }
        bad = [
            adam.predict(ref.advance(clean, shard, b, original[shard]), bank).tolist() for b in alt
        ]
        yield dict(
            dataset=name,
            seed=seed,
            owner=owner,
            orders=orders,
            clean=scores.tolist(),
            shadows=simulated.tolist(),
            stale=bad,
        )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    if sha256((ROOT / "labels-transfer-amendment-v1.txt").read_bytes()).hexdigest() != AMEND:
        raise ValueError("Amendment")
    spec = (ROOT / "labels-transfer-v1.json").read_bytes()
    if sha256(spec).hexdigest() != LOCK or str(torch.__version__).split("+")[0] != "2.12.0":
        raise ValueError("Expected PyTorch 2.12.0 and unchanged design")
    if args.output.exists():
        raise FileExistsError(args.output)
    torch.set_num_threads(1)
    torch.set_num_interop_threads(1)
    torch.set_default_dtype(torch.float64)
    stream = json.loads((ROOT / "stream-v1.json").read_bytes())
    prior = json.loads((ROOT / "results/labels-design-v1.json").read_bytes())["cases"]
    shadows = json.loads((ROOT / "results/labels-shadow-v1.json").read_bytes())["cases"]
    plan = json.loads(spec)
    rows = []
    for data in stream["datasets"]:
        for seed in plan["old_seeds"] + plan["new_seeds"]:
            for r in cases(data, seed):
                if seed in plan["old_seeds"]:
                    i = next(
                        i
                        for i, row in enumerate(prior)
                        if all(row[k] == r[k] for k in ("seed", "dataset", "owner"))
                    )
                    for k in ("clean", "stale", "shadows"):
                        if (shadows if k == "shadows" else prior)[i][k] != r[k]:
                            raise ValueError((r["dataset"], seed, r["owner"], k))
                    if any(shadows[i]["orders"][k] != ids for k, ids in r["orders"].items()):
                        raise ValueError("Selection mismatch")
                rows.append(r)
            print(data["key"], seed, len(rows), flush=True)
    if len(rows) != 308:
        raise ValueError("Missing tests")
    packet = dict(amendment=AMEND, protocol=LOCK, torch="2.12.0", cases=rows)
    with args.output.open("xb") as f:
        f.write(gzip.compress(json.dumps(packet, separators=(",", ":")).encode(), mtime=0))


if __name__ == "__main__":
    main()
