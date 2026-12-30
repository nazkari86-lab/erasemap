"""Deterministic CPU replay of supervised deletion on the official Fashion-MNIST split."""

import argparse
import copy
import gzip
import hashlib
import json
import platform
import random
import ssl
import struct
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PINS = ROOT / "benchmark/vision16/pins.json"
CACHE = ROOT / "private"
TRAIN, TEST, BATCH, CUT = 60000, 10000, 128, 352
SEEDS = (13, 37, 71)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def signature(obj):
    return sha(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode())


def unpack(blob, pin, count, images):
    if len(blob) != pin["bytes"] or sha(blob) != pin["sha256"]:
        raise ValueError("Fashion-MNIST archive checksum")
    raw = gzip.decompress(blob)
    header = (
        struct.pack(">IIII", 2051, count, 28, 28) if images else struct.pack(">II", 2049, count)
    )
    data = raw[len(header) :]
    if not raw.startswith(header) or len(data) != count * (784 if images else 1):
        raise ValueError("Unexpected IDX header or length")
    if sha(data) != pin["payload_sha256"] or (not images and max(data) > 9):
        raise ValueError("Invalid IDX payload")
    return data


def load(pins, split, count, images):
    name = split + ("-images-idx3-ubyte.gz" if images else "-labels-idx1-ubyte.gz")
    path, pin = CACHE / name, pins["files"][name]
    if path.exists():
        return unpack(path.read_bytes(), pin, count, images)
    context = ssl.create_default_context()
    # Python.org macOS installations may not have linked their CA bundle yet.
    if platform.system() == "Darwin" and not context.get_ca_certs():
        context.load_verify_locations("/etc/ssl/cert.pem")
    with urllib.request.urlopen(pins["base"] + name, timeout=60, context=context) as response:
        blob = response.read(pin["bytes"] + 1)
    payload = unpack(blob, pin, count, images)
    with path.open("xb") as f:
        f.write(blob)
    return payload


def plan(seed):
    first, second = list(range(TRAIN)), list(range(TRAIN))
    random.Random(seed).shuffle(first)
    random.Random(seed + 1).shuffle(second)
    sample = random.Random(seed + 1000).sample(first[CUT * BATCH :], BATCH)
    order = [epoch[i : i + BATCH] for epoch in (first, second) for i in range(0, TRAIN, BATCH)]
    return order, {"single": sample[:1], "batch": sample}, first[:BATCH]


def summarize(answers, labels, excluded, arms):
    """Compare the same row IDs, including for the continuation controls."""
    import numpy as np

    removed = np.array(excluded)
    keep = np.ones(TRAIN, dtype=bool)
    keep[removed] = False
    groups = {"removed": removed, "retained": np.flatnonzero(keep), "test": slice(TRAIN, None)}
    result = {}
    for phase in ("now", "next"):
        data = {}
        for arm, states in arms.items():
            row = answers[states[phase]["logits"]]
            data[arm] = (
                np.frombuffer(row["pred"].encode(), dtype=np.uint8) - 48,
                np.array(row["true_ppm"]),
            )
        result[phase] = {}
        for group, idx in groups.items():
            target = labels[idx]
            ref, conf = (v[idx] for v in data["refit"])
            stats = {"n": len(target)}
            for arm, (pred, prob) in data.items():
                stats[arm] = {
                    "correct": int((pred[idx] == target).sum()),
                    "true_ppm_sum": int(prob[idx].sum()),
                    "different_from_refit": int((pred[idx] != ref).sum()),
                    "abs_ppm_from_refit": int(np.abs(prob[idx] - conf).sum()),
                }
            result[phase][group] = stats
    return result


def run():
    import numpy as np
    import torch
    from torch import nn

    torch.set_num_threads(1)
    torch.set_num_interop_threads(1)
    torch.use_deterministic_algorithms(True)
    CACHE.mkdir(exist_ok=True)
    pins = json.loads(PINS.read_bytes())
    splits = (("train", TRAIN), ("t10k", TEST))
    pixels, targets = [
        b"".join(load(pins, split, n, images) for split, n in splits) for images in (True, False)
    ]
    x = torch.from_numpy(np.frombuffer(pixels, np.uint8).copy()).reshape(-1, 1, 28, 28).float()
    x.div_(255)
    labels = np.frombuffer(targets, np.uint8)
    y = torch.from_numpy(labels.astype(np.int64))
    answers = {}

    def fresh(seed):
        torch.manual_seed(seed)
        net = nn.Sequential(
            nn.Conv2d(1, 8, 5, stride=2, padding=2),
            nn.ReLU(),
            nn.Conv2d(8, 16, 3, stride=2, padding=1),
            nn.ReLU(),
            nn.Flatten(),
            nn.Linear(16 * 7 * 7, 10),
        )
        return net, torch.optim.Adam(net.parameters(), lr=0.003, foreach=False)

    def state(pair):
        model, opt = pair
        weights, optimizer = hashlib.sha256(), hashlib.sha256()
        # Fixed tensor layout, with all Adam buffers in parameter order.
        for param in model.parameters():
            weights.update(param.detach().numpy().tobytes())
            for key in ("step", "exp_avg", "exp_avg_sq"):
                optimizer.update(opt.state[param][key].numpy().tobytes())
        return {"weights": weights.hexdigest(), "optimizer": optimizer.hexdigest()}

    def update(pair, ids):
        model, opt = pair
        model.train()
        opt.zero_grad(set_to_none=True)
        loss = nn.functional.cross_entropy(model(x[ids]), y[ids])
        if not torch.isfinite(loss):
            raise ValueError("Non-finite training loss")
        loss.backward()
        opt.step()
        opt.zero_grad(set_to_none=True)

    @torch.no_grad()
    def observe(pair):
        model = pair[0]
        model.eval()
        out = torch.cat([model(batch) for batch in x.split(BATCH)])
        if not torch.isfinite(out).all():
            raise ValueError("Non-finite logits")
        digest = sha(out.numpy().tobytes())
        prob = out.softmax(1).gather(1, y[:, None]).flatten()
        item = {
            "pred": "".join(map(str, out.argmax(1).tolist())),
            "true_ppm": (prob * 1_000_000).round().int().tolist(),
        }
        if answers.setdefault(digest, item) != item:
            raise ValueError("Inconsistent predictions")
        return dict(state(pair), logits=digest, answers=signature(item))

    def both(pair, extra):
        now = observe(pair)
        update(pair, extra)
        return {"now": now, "next": observe(pair)}

    runs = []
    for seed in SEEDS:
        order, requests, extra = plan(seed)
        original = fresh(seed)
        initial = [p.detach().clone() for p in original[0].parameters()]

        def changes(pair, initial=initial):
            counts = [
                int((a != b.detach()).sum())
                for a, b in zip(initial, pair[0].parameters(), strict=True)
            ]
            if min(counts) <= 0:
                raise ValueError("Unchanged parameter tensor")
            return counts

        for row in order[:CUT]:
            update(original, row)
        saved = copy.deepcopy(original)
        for row in order[CUT:]:
            update(original, row)
        baseline = both(copy.deepcopy(original), extra)
        cases = {}
        for mode, ids in requests.items():
            omit = set(ids)
            rows = [[i for i in batch if i not in omit] for batch in order]
            if rows[:CUT] != order[:CUT] or not all(rows) or omit.intersection(extra):
                raise ValueError("Unsafe replay schedule")
            # No checkpoint or tensors from the original trajectory enter the refit.
            refit = fresh(seed)
            for batch in rows[:CUT]:
                update(refit, batch)
            checkpoint = state(refit)
            repair = copy.deepcopy(saved)
            for batch in rows[CUT:]:
                update(refit, batch)
                update(repair, batch)
            stale = copy.deepcopy(original)
            stale[0].load_state_dict(repair[0].state_dict())
            changed = {"refit": changes(refit), "repair": changes(repair)}
            arms = {
                k: both(p, extra)
                for k, p in (("refit", refit), ("repair", repair), ("stale", stale))
            }
            summary = summarize(answers, labels, ids, dict(arms, baseline=baseline))
            cases[mode] = dict(
                excluded=ids,
                first=next(i for i, row in enumerate(rows) if row != order[i]),
                schedule=signature(rows),
                refit_steps=len(rows),
                replay_steps=len(rows) - CUT,
                refit_images=sum(map(len, rows)),
                replay_images=sum(map(len, rows[CUT:])),
                refit_checkpoint=checkpoint,
                changed=changed,
                arms=arms,
                summary=summary,
            )
            print(seed, mode, summary["now"]["test"], flush=True)
        runs.append(
            dict(
                seed=seed,
                schedule=signature(order),
                cut=CUT,
                extra=extra,
                checkpoint=state(saved),
                baseline=baseline,
                changed=changes(original),
                cases=cases,
            )
        )
    return dict(
        format="vision16",
        pins=sha(PINS.read_bytes()),
        code=sha(Path(__file__).read_bytes()),
        python=platform.python_version(),
        torch=torch.__version__,
        numpy=np.__version__,
        device="cpu",
        threads=1,
        machine=platform.machine(),
        system=platform.system(),
        parameters=sum(p.numel() for p in initial),
        labels="".join(map(str, targets)),
        runs=runs,
        answers=answers,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = run()
    args.output.write_text(json.dumps(report, separators=(",", ":"), allow_nan=False) + "\n")
