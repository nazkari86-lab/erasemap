"""Generate the frozen missing-batch study on isolated CPU Adam copies."""

import argparse
import gzip
import json
import random
import sys
from hashlib import sha256
from pathlib import Path

import torch
from torch import nn

sys.path.insert(0, str(Path(__file__).resolve().parent))
import generate_speaker_torch as data

adam = data.adam
digits = data.digits
SEEDS = (1877, 1949, 2017, 2081)


def advance(state, batch):
    return digits.ref.advance([state], 0, batch, state)[0]


def coast(state):
    # grad=None would skip this update. Zero tensors carry through both moments.
    ps = tuple(nn.Parameter(w.clone()) for w in state.weights)
    opt = adam.adam(ps)
    for p, m, v in zip(ps, state.first, state.second, strict=True):
        opt.state[p] = {
            "step": p.new_tensor(float(state.steps)),
            "exp_avg": m.clone(),
            "exp_avg_sq": v.clone(),
        }
        p.grad = torch.zeros_like(p)
    opt.step()
    if any(int(opt.state[p]["step"]) != state.steps + 1 for p in ps):
        raise ValueError("Step skipped")
    result = state._replace(
        weights=tuple(p.detach() for p in ps),
        first=tuple(opt.state[p]["exp_avg"] for p in ps),
        second=tuple(opt.state[p]["exp_avg_sq"] for p in ps),
        steps=state.steps + 1,
    )
    for w, u, m, v in zip(
        state.weights, result.weights, result.first, result.second, strict=True
    ):
        expected = w - 0.001 * (m / (1 - 0.9**result.steps)) / (
            (v / (1 - 0.999**result.steps)).sqrt() + 1e-8
        )
        torch.testing.assert_close(u, expected, rtol=0, atol=1e-12)
    return result


def evaluate(models, probes):
    legal = [[m] for m in models[:8]]
    points, _ = digits.bank.make_bank(legal, probes)
    bank = data.triples(points, 2**-13)
    if len(bank) < 16:
        raise ValueError("Probe bank too small")
    rows = [adam.predict([s], bank).tolist() for s in models]
    return dict(clean=rows[:8], shadows=rows[8:32], stale=rows[32:])


def cases(seed, train, speakers, ids):
    x, y = train
    full = [i for i, j in enumerate(ids) if j >= 5]
    random.Random(1441).shuffle(full)
    prior = digits.fit(train, full, seed)
    for speaker in range(6):
        kept = [i for i in full if speakers[i] != speaker]
        probe = [i for i, j in enumerate(ids) if speakers[i] != speaker and j in (3, 4)]
        test = [i for i, j in enumerate(ids) if speakers[i] != speaker and j < 3]
        if [len(kept), len(probe), len(test), len(set(kept + probe + test))] != [
            2250, 100, 150, 2500
        ]:
            raise ValueError("Speaker split failed")
        clean = digits.fit(train, kept, seed)
        correct = int((adam.predict([clean], x[test]) == y[test]).sum())
        zero = tuple(torch.zeros_like(w) for w in clean.weights)
        more = digits.fit(train, kept, seed, True)
        less = digits.fit(train, kept[:-64], seed)
        starts = [
            clean,
            clean._replace(first=zero, second=zero),
            *(clean._replace(first=m.first, second=m.second) for m in [more, less, prior]),
        ]
        batches = [(x[b], y[b]) for b in torch.tensor(kept[:288]).split(32)]
        for i, first in enumerate(batches[:8]):
            states = [advance(m, first) for m in starts]
            models = [advance(m, second) for m in states for second in batches[:8]]
            before = torch.stack([adam.predict([m], x[probe]) for m in models])
            row = dict(
                seed=seed,
                speaker=speaker,
                first=i,
                correct=correct,
                passive=evaluate(models, x[probe]),
                coast=evaluate([coast(m) for m in models], x[probe]),
                ordinary=evaluate([advance(m, batches[8]) for m in models], x[probe]),
            )
            if not torch.equal(before, torch.stack([adam.predict([m], x[probe]) for m in models])):
                raise ValueError("Base model modified")
            yield row
        print(seed, speaker, correct, flush=True)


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
    train, speakers, ids = data.load()
    rows = [r for seed in SEEDS for r in cases(seed, train, speakers, ids)]
    payload = dict(
        data=data.DIGEST, torch="2.12.0", cases=rows,
        protocol=sha256((digits.ROOT / "gap-v1.txt").read_bytes()).hexdigest(),
    )
    with args.output.open("xb") as f:
        f.write(gzip.compress(json.dumps(payload, separators=(",", ":")).encode(), mtime=0))


if __name__ == "__main__":
    main()
