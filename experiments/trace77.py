"""Reconstruct both historical trajectories from ONE checkpoint; no old weights loaded."""

import argparse
import copy
import gc
import json
import platform
from pathlib import Path

import torch
from torch import nn

from experiments.bank77 import Network, check, from_parquet, signature
from experiments.run_bert_base import digest, hash_state, model_hash
from scripts.audit_random77 import D, design
from scripts.large_inputs import load_model, verify


def difference(left, right):
    for name, x, y in zip(left[0], left[1], right, strict=True):
        if not torch.equal(x, y):
            delta = (x.detach() - y.detach()).abs()
            return dict(
                name=name, count=int(torch.count_nonzero(delta)), maximum=float(delta.max())
            )
    return None


def offsets(model):
    from collections import Counter

    return dict(Counter(p.data_ptr() % 64 for p in model.parameters()))


def run(seed, mode, limit, output, threads):
    torch.set_num_threads(threads)
    torch.use_deterministic_algorithms(True)
    c, _, rows = design(seed, mode)
    cut = c["cut"]
    check(verify({"bert", "bank"}) == c["pins"], "Inputs")
    _, train, test = from_parquet()
    check(signature(train + test) == c["corpus"], "Corpus")
    base, tok = load_model("bert", historical_layout=True)
    torch.manual_seed(seed)
    net = Network(base)
    check(signature(model_hash(net)) == c["init"], "Initial weights")
    ids = tok([s for s, _ in train + test], return_attention_mask=False, truncation=False)[
        "input_ids"
    ]
    check(signature(ids) == c["tokens"], "Tokenizer")
    lengths = list(map(len, ids))
    x = nn.utils.rnn.pad_sequence([torch.tensor(r) for r in ids], batch_first=True)
    y = torch.tensor([k for _, k in train + test])
    raw = (net, torch.optim.AdamW(net.parameters(), lr=4e-5, foreach=False))
    archive = D / f"random-{mode}-{seed}"
    history = [json.loads((archive / f"{arm}.json").read_bytes()) for arm in ("refit", "repair")]
    cpu = platform.processor()
    if Path("/proc/cpuinfo").exists():
        cpu = next(
            line.split(":", 1)[1].strip()
            for line in Path("/proc/cpuinfo").read_text().splitlines()
            if line.startswith("model name")
        )
    record = dict(
        cpu=cpu,
        torch=torch.__version__,
        threads=threads,
        seed=seed,
        mode=mode,
        cut=cut,
        schedule=c["schedule"],
        trace=None,
    )

    def save():
        output.write_text(json.dumps(record, allow_nan=False, indent=1) + "\n")
        print({k: v for k, v in record.items() if k not in ("now", "next")}, flush=True)

    def grad(pair, idx, n):
        model, opt = pair
        model.train()
        torch.manual_seed(100000 * seed + n)
        opt.param_groups[0]["lr"] = 4e-5 * min((n + 1) / 62, (628 - n) / 566) if n < 628 else 2e-5
        opt.zero_grad(set_to_none=True)
        z = x[idx, : max(lengths[i] for i in idx)]
        logits = model(z, z.ne(0).long())
        loss = nn.functional.cross_entropy(logits, y[idx])
        loss.backward()
        return logits.detach(), loss.item()

    def step(pair):
        pair[1].step()
        pair[1].zero_grad(set_to_none=True)

    def diff(a, b, what):
        def items(pair):
            for p in pair[0].parameters():
                if what == "grad":
                    yield p.grad
                elif what == "weight":
                    yield p.detach()
                else:
                    yield pair[1].state[p][what]

        return difference(([k for k, _ in a[0].named_parameters()], items(a)), items(b))

    @torch.no_grad()
    def observe(pair):
        pair[0].eval()
        order = sorted(range(len(train), len(train) + len(test)), key=lengths.__getitem__)
        out = torch.empty(len(test), 77)
        for j in range(0, len(order), 64):
            idx = order[j : j + 64]
            z = x[idx, : max(lengths[i] for i in idx)]
            out[[i - len(train) for i in idx]] = pair[0](z, z.ne(0).long())
        pred = out.argmax(1)
        return dict(
            hash_state(pair),
            logits=digest(out),
            pred=pred.tolist(),
            correct=int((pred == y[len(train) :]).sum()),
        )

    for n in range(cut):
        grad(raw, rows[n], n)
        step(raw)
        if n % 40 == 0:
            print("prefix", n, flush=True)
    clone = copy.deepcopy(raw)
    record["checkpoint"] = hash_state(raw)
    check(hash_state(clone) == record["checkpoint"], "Checkpoint changed on clone")
    record["old_checkpoint"] = all(r["checkpoint"] == record["checkpoint"] for r in history)
    record["offsets"] = [offsets(pair[0]) for pair in (raw, clone)]
    save()
    for n in range(cut, min(cut + limit, len(rows))):
        idx = rows[n]
        if not idx:
            continue
        z, loss = grad(raw, idx, n)
        w, alt = grad(clone, idx, n)
        if n % 25 == 0:
            print(n + 1, loss, alt, flush=True)
        if record["trace"] is None:
            gd = diff(raw, clone, "grad")
            changed = not torch.equal(z, w) or gd is not None
            if changed:
                record["trace"] = dict(
                    step=n + 1, logits_equal=torch.equal(z, w), grad=gd, losses=[loss, alt]
                )
        step(raw)
        step(clone)
        if record["trace"] is None or record["trace"]["step"] == n + 1:
            updates = {k: diff(raw, clone, k) for k in ("weight", "exp_avg", "exp_avg_sq")}
            if any(updates.values()) or record["trace"] is not None:
                if record["trace"] is None:
                    record["trace"] = dict(
                        step=n + 1, logits_equal=True, grad=None, losses=[loss, alt]
                    )
                record["trace"]["updates"] = updates
                save()
    if limit + cut < 628:
        record["partial"] = limit
        save()
        return
    for tag in ("now", "next"):
        if tag == "next":
            for pair in (raw, clone):
                grad(pair, c["continuation"], 628)
                step(pair)
        states = [observe(pair) for pair in (raw, clone)]
        record[tag] = states
        record["old_" + tag] = [s == h[tag] for s, h in zip(states, history, strict=True)]
        record["same_" + tag] = states[0] == states[1]
        save()
    del clone
    gc.collect()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("seed", type=int)
    p.add_argument("mode", choices=["early", "topics", "single"])
    p.add_argument("output", type=Path)
    p.add_argument("--limit", type=int, default=628)
    p.add_argument("--threads", type=int, default=4)
    args = p.parse_args()
    run(args.seed, args.mode, args.limit, args.output, args.threads)
