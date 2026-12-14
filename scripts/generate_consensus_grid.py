"""Reproduce the rounded follow-up, including clean 2-step and 3-step replicas."""

import argparse
import gzip
import json
import sys
from hashlib import sha256
from pathlib import Path

import torch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import generate_consensus as old

from erasemap.consensus import plans

LOCK = "afa1639e028d670292ca9951d5a048b46911df4b958217a4f4b40aba2e52de31"
SEEDS = (2309, 2333, 2347, 2357)


def collect(seed, user, i, quality, good, branches, third, faults, probes):
    def extend(group):
        return group + [old.gap.advance(m, third) for m in group]

    models = [m for s in range(0, 32, 8) for m in extend(good[s : s + 8])]
    clean = models[:16]
    points, meta = old.make_inputs(good[:8], probes)
    original = old.labels(good, points).tolist()
    before = plans(original[:8], original[8:], meta)["common"].points
    ids = old.digits.ref.select_pairs(old.adam.predict([clean[0]], probes).tolist(), 20261214)
    anchors = probes[torch.tensor(ids)]
    a, solved, *_ = old.project(clean, anchors, grid=True)
    b, valid = old.bracket(clean, anchors, grid=True)

    def width(v):
        return (v[:, 0] - v[:, 1]).norm(dim=1)

    take = solved & (~valid | (width(a) <= width(b)))
    best = torch.where(take[:, None, None], a, b)
    base = points[[*before, *range(meta["base"])]].round(decimals=4)
    parts = [base, b[valid].flatten(0, 1), best[solved | valid].flatten(0, 1)]
    inputs = torch.cat(parts)
    if not torch.isfinite(inputs).all() or not torch.equal(inputs, inputs.round(decimals=4)):
        raise ValueError("Inputs outside grid")
    seen = {}
    info = dict(
        ids=[seen.setdefault(tuple(x), j) for j, x in enumerate(inputs.tolist())],
        base=len(base),
        bracket=int(valid.sum()),
        common=int((solved | valid).sum()),
        solved=int(solved.sum()),
        preferred=int(take.sum()),
    )
    table = old.labels(models, inputs)
    faulty = old.labels(extend(branches(faults[:1])), inputs)
    return dict(
        seed=seed,
        user=user,
        first=i,
        quality=quality,
        meta=info,
        table=torch.cat([table, faulty]).tolist(),
    )


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--data", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    if (
        args.output.exists()
        or sha256((old.digits.ROOT / "consensus-grid-v1.txt").read_bytes()).hexdigest() != LOCK
    ):
        raise ValueError("Need frozen protocol and fresh output")
    if torch.__version__.split("+")[0] != "2.12.0":
        raise ValueError("Expected PyTorch 2.12.0")
    torch.set_num_threads(1)
    torch.set_num_interop_threads(1)
    torch.set_default_dtype(torch.float64)
    torch.use_deterministic_algorithms(True)
    data = old.load(args.data)
    packet = dict(
        archive=old.ARCHIVE,
        protocol=LOCK,
        torch="2.12.0",
        rows=[r for seed in SEEDS for r in old.build(seed, *data, experiment=collect)],
    )
    with args.output.open("xb") as f:
        f.write(gzip.compress(json.dumps(packet, separators=(",", ":")).encode(), mtime=0))


if __name__ == "__main__":
    main()
