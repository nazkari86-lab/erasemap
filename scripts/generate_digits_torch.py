"""Generate the OptDigits transfer test using the existing PyTorch Adam and search."""

import argparse
import gzip
import json
import random
import sys
import zipfile
from hashlib import sha256
from pathlib import Path

import torch
from torch import nn
from torch.nn import functional as F

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_label_transfer as bank

adam = bank.adam
ref = bank.ref
ROOT = bank.ROOT
ZIP = ROOT / "optdigits.zip"
DIGEST = "0d7b054fea010270e9b3f06411c654c5e59547732ad626381980baffe0a23fb0"


def data():
    if sha256(ZIP.read_bytes()).hexdigest() != DIGEST:
        raise ValueError("OptDigits archive digest")
    with zipfile.ZipFile(ZIP) as z:
        for name, n in (("tra", 3823), ("tes", 1797)):
            raw = z.read("optdigits." + name).splitlines()
            a = torch.tensor([list(map(int, line.split(b","))) for line in raw if line.strip()])
            if list(a.shape) != [n, 65]:
                raise ValueError("OptDigits shape")
            yield a[:, :64] / 16, a[:, 64]


def fit(train, ids, seed, extra=False):
    x, y = train
    torch.manual_seed(seed)
    layers = nn.Sequential(nn.Linear(64, 32), nn.Tanh(), nn.Linear(32, 10))
    params = tuple(layers.parameters())
    opt = adam.adam(params)
    for epoch in range(5):
        order = list(ids)
        random.Random(7000 + epoch).shuffle(order)
        if extra and epoch == 4:
            order += order[:64]
        for batch in torch.tensor(order).split(64):
            opt.zero_grad(set_to_none=True)
            F.cross_entropy(layers(x[batch]), y[batch]).backward()
            opt.step()
    states = [opt.state[p] for p in params]
    return adam.State(
        tuple(p.detach() for p in params),
        tuple(s["exp_avg"] for s in states),
        tuple(s["exp_avg_sq"] for s in states),
        int(states[0]["step"]),
    )


def cases(seed, train, test):
    x, y = train
    full = list(range(len(y)))
    random.Random(90210).shuffle(full)
    old = fit(train, full, seed)
    for i in range(16):
        kept = [j for k, j in enumerate(full) if k % 16 != i]
        clean = fit(train, kept, seed)
        correct = int((adam.predict([clean], test[0]) == test[1]).sum())
        batches = [(x[b], y[b]) for b in torch.tensor(kept[:512]).split(32)]
        legal = [ref.advance([clean], 0, b, clean) for b in batches]
        points, rr = bank.make_bank(legal, test[0])
        labels = torch.stack([adam.predict(m, points) for m in legal])
        zero = tuple(torch.zeros_like(w) for w in clean.weights)
        sources = (
            clean._replace(first=zero, second=zero),
            fit(train, kept, seed, True),
            fit(train, kept[:-64], seed),
        )
        simulated = torch.stack(
            [adam.predict(ref.advance([clean], 0, b, s), points) for s in sources for b in batches]
        )
        shuffle = list(range(len(points)))
        random.Random(20261214).shuffle(shuffle)
        orders = dict(
            random=shuffle[:16],
            round_robin=rr,
            reset=bank.greedy(labels, simulated[:16], 1),
            shadow=bank.greedy(labels, simulated, 1),
            shadow3=bank.greedy(labels, simulated, 3),
        )

        # Counterfactual states are accessed only after planning.
        def responses(start, points=points, batches=batches):
            return [
                adam.predict(ref.advance([start], 0, b, start), points).tolist() for b in batches
            ]

        faults = dict(
            both=responses(clean._replace(first=old.first, second=old.second)),
            first=responses(clean._replace(first=old.first)),
            second=responses(clean._replace(second=old.second)),
            clock=responses(clean._replace(steps=old.steps)),
            full=responses(old),
            two_clean=[
                adam.predict(ref.advance(m, 0, batches[(k + 1) % 16], m[0]), points).tolist()
                for k, m in enumerate(legal)
            ],
        )
        yield dict(
            dataset="digits",
            seed=seed,
            owner=i + 1,
            correct=correct,
            removed=len(full) - len(kept),
            steps=[old.steps, clean.steps],
            orders=orders,
            clean=labels.tolist(),
            shadows=simulated.tolist(),
            faults=faults,
        )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    if args.output.exists():
        raise FileExistsError(args.output)
    if str(torch.__version__).split("+")[0] != "2.12.0":
        raise ValueError("Expected PyTorch 2.12.0")
    torch.set_num_threads(1)
    torch.set_num_interop_threads(1)
    torch.set_default_dtype(torch.float64)
    torch.use_deterministic_algorithms(True)
    train, test = data()
    rows = []
    for seed in (307, 401, 503, 601):
        rows.extend(cases(seed, train, test))
        print("OptDigits", seed, len(rows), flush=True)
    packet = dict(torch="2.12.0", data=DIGEST, cases=rows)
    with args.output.open("xb") as f:
        f.write(gzip.compress(json.dumps(packet, separators=(",", ":")).encode(), mtime=0))


if __name__ == "__main__":
    main()
