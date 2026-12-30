"""Checkpoint recovery for a final-MLP rank-16 adapter with an independent clean path."""

import argparse
import copy
import hashlib
import json
import platform
import random
from pathlib import Path

import torch
from safetensors.torch import load_file
from torch import nn
from torch.nn import functional as F

from erasemap.rollback import plan

ROOT = Path(__file__).resolve().parents[1]
BATCH = 16
EPOCHS = 6
SEEDS = (13, 37, 71)


def sha(b):
    return hashlib.sha256(b).hexdigest()


def signature(x):
    return sha(json.dumps(x, sort_keys=True, separators=(",", ":"), allow_nan=False).encode())


def digest(t):
    if not t.isfinite().all():
        raise ValueError("non-finite tensor")
    return sha(t.detach().contiguous().numpy().tobytes())


def state(pair):
    model, opt = pair
    weights = [digest(p) for p in model.parameters()]
    d = opt.state_dict()
    buffers = [{k: digest(v) for k, v in d["state"].get(i, {}).items()} for i in range(4)]
    return dict(weights=weights, adam=signature([d["param_groups"], buffers]))


class Adapter(nn.Module):
    def __init__(self, z, h, n):
        super().__init__()
        self.a = nn.Linear(z, 16, bias=False)
        self.b = nn.Linear(16, h, bias=False)
        nn.init.zeros_(self.b.weight)
        self.head = nn.Linear(h, n)

    def forward(self, x, ids):
        h = x["h"][ids] + self.b(self.a(x["z"][ids]))
        if "norm_bias" in x:
            h = F.layer_norm(h, (h.shape[-1],), x["norm_weight"], x["norm_bias"], 1e-5)
        else:
            h = x["norm_weight"] * (h * torch.rsqrt(h.square().mean(-1, keepdim=True) + 1e-5))
        return self.head(F.normalize(h, dim=-1) * 16)


def schedule(n, seed):
    rows = []
    for epoch in range(EPOCHS):
        order = list(range(n))
        random.Random(seed + epoch).shuffle(order)
        rows.extend(order[i : i + BATCH] for i in range(0, n, BATCH))
    return rows


def requests(rows, n, seed):
    order = [i for row in rows for i in row][:n]
    late = random.Random(1000 + seed).sample(order[n // 2 :], 12)
    return {
        "single": late[:1],
        "late": late,
        "global": random.Random(seed + 2000).sample(range(n), 12),
    }


def update(pair, x, y, ids):
    if not ids:
        return
    net, opt = pair
    opt.zero_grad(set_to_none=True)
    loss = F.cross_entropy(net(x, ids), y[ids])
    if not torch.isfinite(loss):
        raise ValueError("non-finite loss")
    loss.backward()
    opt.step()
    opt.zero_grad(set_to_none=True)


def fresh(x, nclass, seed):
    torch.manual_seed(seed)
    model = Adapter(x["z"].shape[1], x["h"].shape[1], nclass)
    return model, torch.optim.AdamW(model.parameters(), lr=0.002, foreach=False)


def load(folder):
    meta = json.loads((folder / "inputs.json").read_bytes())
    data = folder / "features.safetensors"
    pins = json.loads((ROOT / "benchmark/scale16/pins.json").read_bytes())
    if (
        meta["weights"] != pins[meta["model"]]
        or meta["features"] != sha(data.read_bytes())
        or meta["eps"] != 1e-5
    ):
        raise ValueError("input integrity")
    x = load_file(data)
    y = torch.tensor([r[2] for r in meta["inputs"]])
    n = sum(r[0] == 0 for r in meta["inputs"])
    if any(not t.isfinite().all() for t in x.values()) or x["z"].shape[0] != len(y) + int(
        meta["model"] == "vlm"
    ):
        raise ValueError("invalid feature matrix")
    return meta, x, y, n


def trial(folder):
    from scripts.scale_reference import clean

    torch.set_num_threads(1)
    torch.use_deterministic_algorithms(True)
    meta, x, y, n = load(folder)
    c = int(y.max()) + 1
    answers = {}

    @torch.no_grad()
    def record(pair):
        scores = pair[0](x, slice(None))
        key = digest(scores)
        conf = scores[: len(y)].softmax(-1)[torch.arange(len(y)), y]
        answers[key] = dict(
            pred=scores.argmax(-1).tolist(), ppm=(conf.double() * 1000000).round().long().tolist()
        )
        return dict(state(pair), logits=key, answers=signature(answers[key]))

    def both(pair, extra):
        now = record(pair)
        update(pair, x, y, extra)
        return dict(now=now, next=record(pair))

    runs = []
    for seed in SEEDS:
        full = schedule(n, seed)
        first_epoch = full[: (n + BATCH - 1) // BATCH]
        # Prior: each row is equally likely to be the sole deletion.
        alloc = plan(list(map(len, first_epoch)), [3, 3, 2], 1)
        original = fresh(x, c, seed)
        initial = state(original)
        snapshots = {}
        for step, row in enumerate(full):
            if step in [0, *alloc["points"]]:
                snapshots[step] = copy.deepcopy(original)
            update(original, x, y, row)
        cases = {}
        for mode, gone in requests(full, n, seed).items():
            drop = set(gone)
            rows = [[i for i in row if i not in drop] for row in full]
            first = next(i for i, row in enumerate(rows) if row != full[i])
            cut = max(t for t in snapshots if t <= first)
            repair = copy.deepcopy(snapshots[cut])
            saved = state(repair)
            for row in rows[cut:]:
                update(repair, x, y, row)
            extra = [i for i in range(n) if i not in drop][:BATCH]
            stale = copy.deepcopy(original)
            stale[0].load_state_dict(repair[0].state_dict())
            # A separate implementation builds its schedule and state from scratch.
            ref, refcut, refnext = clean(x, y, seed, gone, cut, extra)
            arms = {
                k: both(v, extra)
                for k, v in [
                    ("before", copy.deepcopy(original)),
                    ("repair", repair),
                    ("stale", stale),
                ]
            }
            arms["refit"] = dict(now=record(ref), next=record(refnext))
            cases[mode] = dict(
                gone=gone,
                first=first,
                cut=cut,
                checkpoint=saved,
                reference=refcut,
                rows=signature(rows),
                extra=extra,
                arms=arms,
            )
            print(
                meta["model"],
                seed,
                mode,
                cut,
                "/",
                len(rows),
                "match",
                arms["repair"] == arms["refit"],
                flush=True,
            )
        runs.append(dict(seed=seed, initial=initial, plan=alloc, cases=cases))
    return dict(
        meta=meta,
        system=platform.system(),
        machine=platform.machine(),
        torch=torch.__version__,
        trainer=sha(Path(__file__).read_bytes()),
        reference=sha((ROOT / "scripts/scale_reference.py").read_bytes()),
        trainable=sum(p.numel() for p in original[0].parameters()),
        runs=runs,
        answers=answers,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    report = trial(args.folder)
    args.output.write_text(json.dumps(report, separators=(",", ":"), allow_nan=False) + "\n")
