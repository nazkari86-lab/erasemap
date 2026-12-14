"""Reproducible leave-one-speaker-out replay on the FSDD v1.0.10 archive."""

import argparse
import gzip
import io
import json
import random
import sys
import wave
import zipfile
from hashlib import sha256
from pathlib import Path

import torch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import generate_speech_torch as base

digits = base.digits
adam = digits.adam
ZIP = digits.ROOT / "fsdd-v1.0.10.zip"
DIGEST = "c680098f5d2355ba7cc4bd8b0ca9e0a24c00ebe3b4c552208889a4d28d4fbc2b"
SPEAKERS = ("george", "jackson", "lucas", "nicolas", "theo", "yweweler")
SEEDS = (17, 83, 109, 223, 421, 653, 787, 1103)


def features(raw):
    samples = torch.frombuffer(bytearray(raw), dtype=torch.int16).double()
    samples /= samples.abs().max().clamp_min(1)
    spec = torch.stft(
        samples,
        256,
        hop_length=80,
        win_length=200,
        window=torch.hann_window(200),
        center=False,
        return_complex=True,
    )
    energy = spec[1:].abs().square().view(16, 8, -1).mean(dim=1)
    logs = (energy + 1e-5).log()
    return torch.cat([part.mean(dim=1) for part in torch.tensor_split(logs, 4, dim=1)]) / 4


def load():
    if sys.byteorder != "little" or sha256(ZIP.read_bytes()).hexdigest() != DIGEST:
        raise ValueError("Expected FSDD v1.0.10 on a little-endian machine")
    vectors, labels, speakers, indices, used = [], [], [], [], set()
    with zipfile.ZipFile(ZIP) as z:
        for i, speaker in enumerate(SPEAKERS):
            for d in range(10):
                for j in range(50):
                    name = f"free-spoken-digit-dataset-1.0.10/recordings/{d}_{speaker}_{j}.wav"
                    with wave.open(io.BytesIO(z.read(name))) as wav:
                        if wav.getparams()[:3] != (1, 2, 8000):
                            raise ValueError("Audio format")
                        frames = wav.readframes(wav.getnframes())
                    used.add(sha256(frames).digest())
                    vectors.append(features(frames))
                    labels.append(d)
                    speakers.append(i)
                    indices.append(j)
    x = torch.stack(vectors)
    if x.shape != (3000, 64) or not torch.isfinite(x).all() or len(used) != 3000:
        raise ValueError("Unexpected recordings")
    return (x, torch.tensor(labels)), speakers, indices


def triples(points, shift):
    extended = torch.stack((points, points * (1 - shift), points * (1 + shift)), 1)
    expanded = extended.flatten(0, 1)
    if len(set(map(tuple, expanded.tolist()))) != len(expanded):
        raise ValueError("Coincident inputs")
    return expanded


def cases(seed, train, speaker, index):
    x, y = train
    full = [i for i, j in enumerate(index) if j >= 5]
    random.Random(1441).shuffle(full)
    prior = digits.fit(train, full, seed)
    for owner in range(6):
        kept = [i for i in full if speaker[i] != owner]
        probe = [i for i, j in enumerate(index) if speaker[i] != owner and j in (3, 4)]
        test = [i for i, j in enumerate(index) if speaker[i] != owner and j < 3]
        if len(kept) != 2250 or len(probe) != 100 or len(test) != 150:
            raise ValueError("Incorrect speaker split")
        if len(set(kept + probe + test)) != 2500:
            raise ValueError("Split overlap")
        clean = digits.fit(train, kept, seed)
        correct = int((adam.predict([clean], x[test]) == y[test]).sum())
        batches = [(x[b], y[b]) for b in torch.tensor(kept[:256]).split(32)]
        legal = base.updates(clean, batches)
        points, _ = digits.bank.make_bank(legal, x[probe])
        order = list(probe)
        random.Random(151).shuffle(order)
        natural = x[order]
        zero = tuple(torch.zeros_like(w) for w in clean.weights)
        more = digits.fit(train, kept, seed, True)
        less = digits.fit(train, kept[:-64], seed)
        shadows = []
        for m, v in ((zero, zero), (more.first, more.second), (less.first, less.second)):
            shadows.extend(base.updates(clean._replace(first=m, second=v), batches))

        def evaluate(models, p):
            return [adam.predict(m, p).tolist() for m in models]

        def responses(models, points=points, natural=natural):
            return dict(
                near=evaluate(models, triples(points, 2**-13)),
                far=evaluate(models, triples(points, 2**-7)),
                raw=evaluate(models, natural),
            )

        references = responses(legal)
        proxies = responses(shadows)
        # The fault simulations below never participate in point or order selection.
        alt = clean._replace(first=prior.first, second=prior.second)
        if not torch.equal(adam.predict([alt], x[test]), adam.predict([clean], x[test])):
            raise ValueError("Mismatch before training")
        held = [
            digits.ref.advance(m, 0, batches[(j + 3) % 8], m[0]) for j, m in enumerate(legal[:8])
        ]
        yield dict(
            seed=seed,
            speaker=owner,
            correct=correct,
            steps=[prior.steps, clean.steps],
            removed=len(full) - len(kept),
            centers=len(points),
            clean=references,
            shadows=proxies,
            both=responses(base.updates(alt, batches)),
            first=responses(base.updates(clean._replace(first=prior.first), batches))["near"],
            second=responses(base.updates(clean._replace(second=prior.second), batches))["near"],
            clock=responses(base.updates(clean._replace(steps=prior.steps), batches))["near"],
            outside=responses(held)["near"],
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
    train, who, index = load()
    rows = []
    for seed in SEEDS:
        rows.extend(cases(seed, train, who, index))
        print("FSDD", seed, len(rows), flush=True)
    payload = dict(data=DIGEST, torch="2.12.0", cases=rows)
    with args.output.open("xb") as f:
        f.write(gzip.compress(json.dumps(payload, separators=(",", ":")).encode(), mtime=0))


if __name__ == "__main__":
    main()
