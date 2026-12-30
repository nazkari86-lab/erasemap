"""Replay deletion on two non-Transformer classifiers. The CSV refit is a separate program."""

import argparse
import copy
import json
from pathlib import Path

import torch
from torch import nn
from transformers import BertTokenizer

from experiments.bank77 import batches, check, from_parquet, layout, sha, signature
from experiments.random_draw import MODES, SEEDS, choose, rollback
from experiments.run_bert_base import digest, hash_state
from scripts.large_inputs import CACHE, MANIFEST, ROOT, validate, verify
from scripts.verify_pulse import authenticate

D = ROOT / "benchmark/diagnosis77"
FRESH = 6773120
ARCH = ("cnn", "gru")


class Classifier(nn.Module):
    """Same token IDs, fresh random weights. No pretrained encoder or frozen layer."""

    def __init__(self, arch):
        super().__init__()
        self.word = nn.Embedding(30522, 48, padding_idx=0)
        self.cnn = arch == "cnn"
        self.encoder = (
            nn.Conv1d(48, 128, 3, padding=1)
            if self.cnn
            else nn.GRU(48, 64, batch_first=True, bidirectional=True)
        )
        self.head = nn.Sequential(nn.Dropout(0.15), nn.Linear(128, 77))

    def forward(self, ids):
        v = self.word(ids)
        h = (
            self.encoder(v.transpose(1, 2)).transpose(1, 2).relu()
            if self.cnn
            else self.encoder(v)[0]
        )
        return self.head(h.masked_fill(ids.eq(0).unsqueeze(-1), -torch.inf).amax(1))


def tokenize(text):
    path = CACHE / "bert/vocab.txt"
    validate(path, json.loads(MANIFEST.read_bytes())["bert/vocab.txt"])
    tokenizer = BertTokenizer(vocab=str(path), do_lower_case=True)
    ids = tokenizer(text, return_attention_mask=False, truncation=False)["input_ids"]
    check(
        signature(ids) == "4282aea67ce81903a354a0ee1075bbc8a86409041306b989d449efe566b9c8e3",
        "Token IDs",
    )
    return nn.utils.rnn.pad_sequence([torch.tensor(row) for row in ids], batch_first=True), list(
        map(len, ids)
    )


def cases(seed, series):
    if series == "new":
        return list(MODES)
    return ["topics", "early"] if seed == 71 else ["topics"]


def start():
    p = argparse.ArgumentParser()
    p.add_argument("arch", choices=ARCH)
    p.add_argument("seed", type=int, choices=SEEDS)
    p.add_argument("series", choices=["new", "old"])
    p.add_argument("dest", type=Path)
    args = p.parse_args()
    torch.set_num_threads(1)
    torch.set_num_interop_threads(1)
    torch.use_deterministic_algorithms(True)
    args.dest.mkdir(parents=True, exist_ok=True)
    return args


def run(args, *, reviewer_draw=None):
    arch, seed, series = args.arch, args.seed, args.series
    verify({"bank"})
    _, train, test = from_parquet()
    x, lens = tokenize([s for s, _ in train + test])
    y = torch.tensor([i for _, i in train + test])
    left, right, _ = layout(train, seed)
    order = batches(left, lens, seed) + batches(right, lens, seed + 1)
    cases_by_cut = {}
    for mode in cases(seed, series):
        if series == "new":
            salt = (
                authenticate(json.loads((D / "pulse.json").read_bytes()), FRESH)
                if reviewer_draw is None
                else reviewer_draw
            )
            gone = choose(y[:10003].tolist(), salt, seed, mode, prefix=left)
        else:
            gone = json.loads(
                (D.parent / f"random77/random-{mode}-{seed}/repair.json").read_bytes()
            )["common"]["excluded"]
        drop = set(gone)
        _, cut = rollback(order, drop)
        clean = [[k for k in row if k not in drop] for row in order]
        more = sorted(set(left) - drop, key=lambda i: sha(f"continuation/{seed}/{i}".encode()))[:32]
        check(
            sorted(k for row in clean for k in row) == sorted(list(set(range(10003)) - drop) * 2),
            "Exposures",
        )
        cases_by_cut.setdefault(cut, []).append((mode, gone, clean, more))

    def update(pair, idx, n):
        if not idx:
            return
        m, opt = pair
        m.train()
        torch.manual_seed(seed * 100000 + n)
        opt.zero_grad(set_to_none=True)
        feat = x[idx, : max(lens[i] for i in idx)]
        loss = nn.functional.cross_entropy(m(feat), y[idx])
        check(torch.isfinite(loss).item(), "Loss")
        loss.backward()
        opt.step()
        opt.zero_grad(set_to_none=True)

    @torch.no_grad()
    def observe(pair):
        m = pair[0]
        m.eval()
        out = torch.cat([m(t) for t in x[10003:].split(64)])
        pred = out.argmax(1)
        return dict(
            hash_state(pair),
            logits=digest(out),
            pred=pred.tolist(),
            correct=int((pred == y[10003:]).sum()),
        )

    torch.manual_seed(seed)
    model = Classifier(arch)
    init = [p.detach().clone() for p in model.parameters()]
    original = model, torch.optim.AdamW(model.parameters(), lr=0.005, foreach=False)
    saved = {}
    for n, row in enumerate(order):
        if n in cases_by_cut:
            saved[n] = copy.deepcopy(original)
        update(original, row, n)
    baseline = observe(original)
    for cut, requests in cases_by_cut.items():
        for mode, gone, clean, more in requests:
            pair = copy.deepcopy(saved[cut])
            cp = hash_state(pair)
            for n in range(cut, len(clean)):
                update(pair, clean[n], n)
            now = observe(pair)
            stale = copy.deepcopy(original)
            stale[0].load_state_dict(pair[0].state_dict())
            stale_now = observe(stale)
            updated = [
                int(torch.count_nonzero(p.detach() != q))
                for p, q in zip(pair[0].parameters(), init, strict=True)
            ]
            check(min(updated) > 0, "Frozen tensor")
            update(stale, more, 628)
            update(pair, more, 628)
            result = dict(
                arm="repair",
                arch=arch,
                seed=seed,
                series=series if reviewer_draw is None else "blind",
                mode=mode,
                cut=cut,
                excluded=gone,
                schedule=signature(clean),
                more=more,
                corpus=signature(train + test),
                count=sum(p.numel() for p in model.parameters()),
                changed=updated,
                checkpoint=cp,
                original=baseline,
                now=now,
                next=observe(pair),
                stale_now=stale_now,
                stale_next=observe(stale),
                torch=torch.__version__,
            )
            with (args.dest / f"{series}-{mode}-repair.json").open("x") as f:
                json.dump(result, f, separators=(",", ":"), allow_nan=False)
            print(arch, seed, mode, cut, now["correct"], flush=True)


if __name__ == "__main__":
    run(start())
