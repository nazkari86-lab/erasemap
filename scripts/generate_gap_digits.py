"""Separate transfer arm of the incomplete-log experiment on UCI OptDigits."""

import argparse
import gzip
import json
import random
import sys
from hashlib import sha256
from pathlib import Path

import torch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import generate_gap_torch as gap

digits = gap.digits
SEEDS = (2083, 2099, 2111, 2129)


def cases(seed, train, test):
    x, y = train
    full = list(range(len(y)))
    random.Random(90210).shuffle(full)
    old = digits.fit(train, full, seed)
    probe = test[0][:100]
    for block in range(8):
        kept = [v for i, v in enumerate(full) if i % 8 != block]
        if len(kept) not in (3345, 3346):
            raise ValueError("Unexpected split")
        clean = digits.fit(train, kept, seed)
        correct = int((gap.adam.predict([clean], test[0][100:]) == test[1][100:]).sum())
        zero = tuple(torch.zeros_like(w) for w in clean.weights)
        more = digits.fit(train, kept, seed, True)
        less = digits.fit(train, kept[:-64], seed)
        starts = [
            clean,
            clean._replace(first=zero, second=zero),
            *(clean._replace(first=m.first, second=m.second) for m in [more, less, old]),
        ]
        batches = [(x[b], y[b]) for b in torch.tensor(kept[:288]).split(32)]
        for i, first in enumerate(batches[:8]):
            states = [gap.advance(m, first) for m in starts]
            models = [gap.advance(m, q) for m in states for q in batches[:8]]
            yield dict(
                seed=seed,
                block=block,
                first=i,
                correct=correct,
                passive=gap.evaluate(models, probe),
                coast=gap.evaluate([gap.coast(m) for m in models], probe),
                ordinary=gap.evaluate([gap.advance(m, batches[8]) for m in models], probe),
            )
        print(seed, block, correct, flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", required=True, type=Path)
    args = p.parse_args()
    if args.output.exists():
        raise FileExistsError(args.output)
    if str(torch.__version__).split("+")[0] != "2.12.0":
        raise ValueError("Expected CPU PyTorch 2.12.0")
    torch.set_num_threads(1)
    torch.set_num_interop_threads(1)
    torch.set_default_dtype(torch.float64)
    torch.use_deterministic_algorithms(True)
    train, test = digits.data()
    payload = dict(
        data=digits.DIGEST,
        torch="2.12.0",
        protocol=sha256((digits.ROOT / "gap-transfer-v1.txt").read_bytes()).hexdigest(),
        cases=[r for seed in SEEDS for r in cases(seed, train, test)],
    )
    with args.output.open("xb") as f:
        f.write(gzip.compress(json.dumps(payload, separators=(",", ":")).encode(), mtime=0))


if __name__ == "__main__":
    main()
