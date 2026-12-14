"""Frozen two-length schedule on UCI Spoken Arabic Digit. The source has no speaker IDs."""

from __future__ import annotations

import argparse
import gzip
import json
import random
import re
import sys
import zipfile
from hashlib import sha256
from pathlib import Path

import torch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import generate_digits_torch as digits

ZIP = digits.ROOT / "spoken-arabic-digit.zip"
DIGEST = "3c8c83404289c49631605421830872be337d92d887e61798385aacbe9423010d"
SEEDS = (719, 809, 907, 1009)
adam = digits.adam


def load():
    """No normalizer fitted on the pre-erasure population."""
    if sha256(ZIP.read_bytes()).hexdigest() != DIGEST:
        raise ValueError("Archive digest")
    with zipfile.ZipFile(ZIP) as z:
        for split, n in (("Train", 660), ("Test", 220)):
            text = z.read(split + "_Arabic_Digit.txt")
            vectors = []
            for b in re.split(rb"\n\s*\n", text):
                if not b.strip():
                    continue
                frames = torch.tensor([list(map(float, x.split())) for x in b.strip().splitlines()])
                if frames.shape[1] != 13 or not 4 <= len(frames) <= 93:
                    raise ValueError("Invalid utterance")
                means = [x.mean(0) for x in torch.tensor_split(frames, 4)]
                sd = frames.std(dim=0, correction=0)[1:]
                vectors.append(torch.cat([*means, sd]) / 3)
            x = torch.stack(vectors)
            if tuple(x.shape) != (10 * n, 64) or not torch.isfinite(x).all():
                raise ValueError("Invalid split")
            yield x, torch.arange(10).repeat_interleave(n)


def updates(state, batches):
    """Eight single batches and eight authorized next-batch pairs."""

    def advance(s, b):
        return digits.ref.advance([s], 0, b, s)[0]

    first = [advance(state, b) for b in batches]
    pairs = [advance(s, batches[(i + 1) % 8]) for i, s in enumerate(first)]
    return [[s] for s in first + pairs]


def cases(seed, train, test):
    x, y = train
    full = list(range(len(y)))
    random.Random(6127).shuffle(full)
    old = digits.fit(train, full, seed)
    for i in range(16):
        kept = [j for k, j in enumerate(full) if k % 16 != i]
        clean = digits.fit(train, kept, seed)
        correct = int((adam.predict([clean], test[0]) == test[1]).sum())
        batches = [(x[b], y[b]) for b in torch.tensor(kept[:256]).split(32)]
        legal = updates(clean, batches)
        points, _ = digits.bank.make_bank(legal, test[0])

        def responses(models, points=points):
            return [adam.predict(m, points).tolist() for m in models]

        labels = responses(legal)
        zero = tuple(torch.zeros_like(w) for w in clean.weights)
        extra = digits.fit(train, kept, seed, True)
        early = digits.fit(train, kept[:-64], seed)
        proxies = []
        for m, v in ((zero, zero), (extra.first, extra.second), (early.first, early.second)):
            proxies.extend(responses(updates(clean._replace(first=m, second=v), batches)))
        # A shadow never sees the erased examples. No faults guide the probe bank.
        actual = clean._replace(first=old.first, second=old.second)
        two_more = [
            digits.ref.advance(s, 0, batches[(j + 3) % 8], s[0]) for j, s in enumerate(legal[:8])
        ]
        yield dict(
            dataset="speech",
            seed=seed,
            block=i,
            removed=len(full) - len(kept),
            correct=correct,
            clean=labels,
            shadows=proxies,
            both=responses(updates(actual, batches)),
            first=responses(updates(clean._replace(first=old.first), batches)),
            second=responses(updates(clean._replace(second=old.second), batches)),
            clock=responses(updates(clean._replace(steps=old.steps), batches)),
            outside=responses(two_more),
        )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    if args.output.exists():
        raise FileExistsError(args.output)
    if str(torch.__version__).split("+")[0] != "2.12.0":
        raise ValueError("Expected CPU PyTorch 2.12.0")
    torch.set_num_threads(1)
    torch.set_num_interop_threads(1)
    torch.set_default_dtype(torch.float64)
    torch.use_deterministic_algorithms(True)
    train, test = load()
    rows = []
    for seed in SEEDS:
        rows.extend(cases(seed, train, test))
        print("Speech", seed, len(rows), flush=True)
    packet = dict(torch="2.12.0", data=DIGEST, cases=rows)
    with args.output.open("xb") as f:
        f.write(gzip.compress(json.dumps(packet, separators=(",", ":")).encode(), mtime=0))


if __name__ == "__main__":
    main()
