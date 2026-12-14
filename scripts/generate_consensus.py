"""CPU hand-posture replicas. Only clean reference derivatives enter the pair solver."""

import argparse
import csv
import gzip
import json
import random
import sys
import zipfile
from collections import defaultdict
from hashlib import sha256
from pathlib import Path

import torch
from torch import nn
from torch.nn import functional as F

sys.path.insert(0, str(Path(__file__).resolve().parent))
import generate_gap_torch as gap

adam = gap.adam
digits = gap.digits
LOCK = "6dab4f7542fccfb0279abb08a81a8f30bec3445ac7d4a5822585523e7472813a"
ARCHIVE = "285e0ebefbb501342fd8cf431f88591cb253045920a98e97766da1d07d6e35a8"
TRAIN = (0, 1, 2, 5, 6, 8, 9, 10)
SEEDS = (2203, 2221, 2237, 2267)


def features(record):
    markers = []
    for i in range(0, 36, 3):
        point = record[i : i + 3]
        if point != ["?"] * 3:
            markers.append([float(v) / 100 for v in point])
    if not 3 <= len(markers) <= 12:
        raise ValueError("Invalid marker count")
    a = torch.tensor(sorted(markers))
    x = torch.cat([a, a.norm(dim=1, keepdim=True)], dim=1)
    return torch.cat(
        [
            F.pad(a.flatten(), (0, 36 - a.numel())),
            (torch.arange(12) < len(a)).double(),
            x.amin(0),
            x.amax(0),
            x.mean(0),
            x.std(0, correction=0),
        ]
    )


def load(path):
    if sha256(path.read_bytes()).hexdigest() != ARCHIVE:
        raise ValueError("Hand posture source changed")
    with zipfile.ZipFile(path) as z:
        rows = csv.reader(z.read("Postures.csv").decode().splitlines())
        if next(rows)[:2] != ["Class", "User"] or set(next(rows)) != {"0"}:
            raise ValueError("Missing schema or metadata")
        buckets = defaultdict(list)
        for label, user, *row in rows:
            buckets[int(user), int(label)].append(row)
    rng = random.Random(3515)
    ids, vectors, labels = [], [], []
    for user in (*TRAIN, 11, 12, 13, 14):
        for label in range(1, 6):
            for record in rng.sample(buckets[user, label], 100):
                ids.append(user)
                vectors.append(features(record))
                labels.append(label - 1)
    x, y = torch.stack(vectors), torch.tensor(labels)
    if x.shape != (6000, 64) or not torch.isfinite(x).all():
        raise ValueError("Invalid features")
    parts = [set(map(tuple, q.tolist())) for q in (x[:4000], x[4000:5000], x[5000:])]
    if any(parts[i] & parts[j] for i in range(3) for j in range(i)):
        raise ValueError("Exact feature overlap across subjects")
    return (x[:4000], y[:4000]), ids[:4000], x[4000:5000], (x[5000:], y[5000:])


def fit(train, ids, seed, extra=False):
    x, y = train
    torch.manual_seed(seed)
    layers = nn.Sequential(nn.Linear(64, 32), nn.Tanh(), nn.Linear(32, 5))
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


def labels(models, x):
    return torch.stack([adam.predict([m], x) for m in models])


def project(clean, anchors, *, grid=False):
    """Intersect replica pairwise margins per direction with batched damped Newton steps."""
    left, right = anchors.unbind(1)

    def first(x):
        return adam.predict([clean[0]], x)

    a = first(left)
    for _ in range(24):
        mid = (left + right) / 2
        side = (first(mid) == a)[:, None]
        left, right = torch.where(side, mid, left), torch.where(side, right, mid)
    b = first(right)
    if not (a != b).all():
        raise ValueError("Lost initial bracket")
    center = (left + right) / 2
    w, h, out, bias = [torch.stack(v) for v in zip(*(m.weights for m in clean), strict=True)]
    contrast = out[:, a] - out[:, b]
    offset = bias[:, a] - bias[:, b]

    def system(x):
        z = torch.tanh(x @ w.transpose(1, 2) + h[:, None])
        residual = (z * contrast).sum(-1) + offset
        grad = ((1 - z.square()) * contrast) @ w
        return residual.T, grad.transpose(0, 1)

    x = center
    for _ in range(12):
        r, jac = system(x)
        jt = jac.transpose(1, 2)
        coeff = torch.linalg.solve(jac @ jt + torch.eye(len(clean)) * 1e-12, r.unsqueeze(-1))
        step = (jt @ coeff).squeeze(-1)
        x = x - step / step.norm(dim=1, keepdim=True).clamp_min(1)
    residue, jac = system(x)
    normal = F.normalize(jac.mean(1), dim=1)
    scales = torch.tensor([2.0**i for i in range(-18, 1)])
    delta = normal[None] * scales[:, None, None]
    trials = torch.stack([x[None] + delta, x[None] - delta], dim=2)
    if grid:
        trials = trials.round(decimals=4)
    scores = labels(clean, trials.flatten(0, 2)).reshape(len(clean), len(scales), len(x), 2)
    okay = ((scores[..., 0] == a) & (scores[..., 1] == b)).all(0)
    if not torch.isfinite(trials).all():
        raise ValueError("Nonfinite projection")
    idx = okay.long().argmax(0)
    directions = torch.arange(len(x))
    selected = trials[idx, directions]
    offset = delta[idx, directions]
    unprojected = torch.stack([center + offset, center - offset], dim=1)
    return selected, okay.any(0), unprojected, residue.abs().amax(1), (x - center).norm(dim=1)


def bracket(clean, anchors, *, grid=False):
    """Shrink each endpoint while all replicas keep their original label."""
    if grid:
        anchors = anchors.round(decimals=4)
    a, b = anchors.unbind(1)
    ya, yb = labels(clean, a), labels(clean, b)
    good = ((ya == ya[0]) & (yb == yb[0])).all(0) & (ya[0] != yb[0])

    def shrink(start, end, initial):
        for _ in range(24):
            mid = (start + end) / 2
            if grid:
                mid = mid.round(decimals=4)
            same = (labels(clean, mid) == initial).all(0)[:, None]
            start, end = torch.where(same, mid, start), torch.where(same, end, mid)
        return start

    return torch.stack([shrink(a, b, ya), shrink(b, a, yb)], 1), good


def make_inputs(clean, probes):
    base, _ = digits.bank.make_bank([[m] for m in clean], probes)
    base = gap.data.triples(base, 2**-13)
    pairs = digits.ref.select_pairs(adam.predict([clean[0]], probes).tolist(), 20261214)
    anchors = probes[torch.tensor(pairs)]
    projected, solved, raw, errors, shifts = project(clean, anchors)
    ends, valid = bracket(clean, anchors)

    def width(pair):
        return (pair[:, 1] - pair[:, 0]).norm(dim=1)

    better = solved & (~valid | (width(projected) <= width(ends)))
    joined = torch.where(better[:, None, None], projected, ends)
    data = [base]
    information = {}
    for name, pts, ok in [
        ("raw", raw, torch.ones_like(valid)),
        ("bracket", ends, valid),
        ("common", joined, valid | solved),
    ]:
        selected = pts[ok].flatten(0, 1)
        if name != "raw" and len(selected):
            y = labels(clean, selected)
            if not (y == y[0]).all() or (y[0, ::2] == y[0, 1::2]).any():
                raise ValueError("Unverified consensus")
        information[name] = [round(x, 10) for x in width(pts[ok]).tolist()]
        data.append(selected)
    information.update(
        base=len(base),
        solved=int(solved.sum()),
        preferred=int(better.sum()),
        residual=round(float(errors.max()), 12),
        max_shift=round(float(shifts.max()), 6),
    )
    inputs = torch.cat(data)
    # Keep source tags even for shared inputs. Never ask the same input twice.
    for key, values in (("ids", inputs), ("rounded_ids", inputs.round(decimals=4))):
        seen = {}
        information[key] = [seen.setdefault(tuple(x), i) for i, x in enumerate(values.tolist())]
    return inputs, information


def build(seed, train, users, probes, test, *, experiment=None):
    x, y = train
    full = list(range(len(users)))
    random.Random(3535).shuffle(full)
    prior = fit(train, full, seed)
    for user in TRAIN:
        kept = [i for i in full if users[i] != user]
        if len(kept) != 3500:
            raise ValueError("Incomplete exclusion")
        clean = fit(train, kept, seed)
        quality = int((adam.predict([clean], test[0]) == test[1]).sum())
        zero = tuple(torch.zeros_like(w) for w in clean.weights)
        sources = [fit(train, kept, seed, True), fit(train, kept[:-64], seed)]
        starts = [
            clean,
            clean._replace(first=zero, second=zero),
            *(clean._replace(first=m.first, second=m.second) for m in sources),
        ]
        faults = [
            clean._replace(first=prior.first, second=prior.second),
            clean._replace(first=prior.first),
            clean._replace(second=prior.second),
            clean._replace(steps=prior.steps),
        ]
        batches = [(x[b], y[b]) for b in torch.tensor(kept[:288]).split(32)]
        for i, first in enumerate(batches[:8]):

            def branches(states, first=first, batches=batches):
                return [
                    gap.advance(s, b)
                    for m in states
                    for s in [gap.advance(m, first)]
                    for b in batches[:8]
                ]

            good = branches(starts)
            if experiment is not None:
                yield experiment(seed, user, i, quality, good, branches, batches[8], faults, probes)
                continue
            points, meta = make_inputs(good[:8], probes)
            reference = labels(good, points)
            bad = branches(faults) + [gap.advance(m, batches[8]) for m in good[:8]]
            result = torch.cat([reference, labels(bad, points)])
            rounded = labels(good[:8] + bad[:8], points.round(decimals=4))
            yield dict(
                seed=seed,
                user=user,
                first=i,
                quality=quality,
                meta=meta,
                table=result.tolist(),
                rounded=rounded.tolist(),
            )
        print(seed, user, quality, flush=True)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--data", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    if (
        args.output.exists()
        or sha256((digits.ROOT / "consensus-v1.txt").read_bytes()).hexdigest() != LOCK
    ):
        raise ValueError("Need a fresh destination and original design")
    if torch.__version__.split("+")[0] != "2.12.0":
        raise ValueError("Expected PyTorch 2.12.0")
    torch.set_num_threads(1)
    torch.set_num_interop_threads(1)
    torch.set_default_dtype(torch.float64)
    torch.use_deterministic_algorithms(True)
    data = load(args.data)
    packet = dict(
        archive=ARCHIVE,
        protocol=LOCK,
        torch="2.12.0",
        rows=[r for seed in SEEDS for r in build(seed, *data)],
    )
    with args.output.open("xb") as f:
        f.write(gzip.compress(json.dumps(packet, separators=(",", ":")).encode(), mtime=0))


if __name__ == "__main__":
    main()
