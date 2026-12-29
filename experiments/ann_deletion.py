"""Freeze predictions on Fashion-MNIST. No use of the benchmark answers here."""

import hashlib
import json
from collections import Counter
from pathlib import Path

import h5py
import numpy as np

from erasemap.overlay import prefix_merge

ROOT = Path(__file__).resolve().parents[1]
FINGERPRINT = "7f24e5122b71346346686a6ea80e08d9145b9c020f9f2db4c4c799dfcfc96a07"
DOWNLOAD = "https://ann-benchmarks.com/fashion-mnist-784-euclidean.hdf5"
N, COUNT, K = 60000, 10000, 10


def freeze(path):
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != FINGERPRINT:
            raise ValueError("Unexpected upstream file")
    with h5py.File(path, "r") as data:
        train = np.asarray(data["train"], dtype=np.float64)
        test = np.asarray(data["test"], dtype=np.float64)
    if train.shape != (N, 784) or test.shape != (COUNT, 784):
        raise ValueError("Unexpected shape")
    for a in (train, test):
        if not (a.min() >= 0 and a.max() <= 255 and np.equal(a, a.astype(np.uint8)).all()):
            raise ValueError("Expected byte-valued coordinates")
    deleted = list(range(0, N, 10))
    dead = set(deleted)
    result = []
    stats = Counter()
    norms = np.einsum("ij,ij->i", train, train)
    # All intermediates are integers smaller than 2^53. Sorting uses exact int64 keys.
    for start in range(0, COUNT, 64):
        block = test[start : start + 64]
        distances = np.einsum("ij,ij->i", block, block)[:, None] + norms - 2 * (block @ train.T)
        keys = distances.astype(np.int64) * N + np.arange(N)
        for row in keys:
            width = K
            while True:
                candidates = np.partition(row, width - 1)[:width]
                prefix = [divmod(int(t), N) for t in np.sort(candidates)]
                if width == K:
                    missing = sum(j in dead for _, j in prefix)
                    stats["restored_hits"] += missing
                    stats["affected_queries"] += int(missing > 0)
                answer = prefix_merge(prefix, [], N, K, deleted=deleted)
                if answer is not None:
                    break
                if width == N:
                    raise ValueError("No answer after full scan")
                width = min(width * 2, N)
            stats[f"prefix_{width}"] += 1
            result.append(answer)
    return result, dict(stats)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    answers, report = freeze(args.input)
    content = json.dumps(answers, separators=(",", ":")).encode("ascii")
    with args.output.open("xb") as output:
        output.write(content)
    print(json.dumps(dict(predictions=hashlib.sha256(content).hexdigest(), stats=report)))
