"""Full BANKING77 deletion experiment. Only pinned public data, CPU training."""

import argparse
import copy
import csv
import hashlib
import io
import json
import platform
import random
import time
from pathlib import Path
from urllib.request import urlopen

import pyarrow.parquet as pq
import torch
import transformers
from torch import nn

from experiments.run_bert_base import digest, hash_state, model_hash
from scripts.large_inputs import BANK, ROOT, load_model, verify

BASE = "https://raw.githubusercontent.com/PolyAI-LDN/task-specific-datasets/57ec275d8078af65b7731c2a98be812d844a6d6b/banking_data/"
PINS = {
    "train.csv": "b06e26ac675513959a63135f11b94ea7786ed02da65db93a5650d8838cbc664b",
    "test.csv": "d12d6e3bc4c3103966ae786dc435913c0c563dfa328f5a3646d0e62cfeeb474d",
    "categories.json": "53261da888122daf2d120d925458631d9619e15d82e56052e7a42e535ce32b63",
}
N = 77
SIZE = 109541453


def check(ok, message):
    if not ok:
        raise ValueError(message)


def sha(b):
    return hashlib.sha256(b).hexdigest()


def signature(x):
    return sha(json.dumps(x, sort_keys=True, separators=(",", ":")).encode())


def get_original(folder, download):
    def read(name):
        p = folder / name
        if not p.exists() and download:
            folder.mkdir(parents=True, exist_ok=True)
            with urlopen(BASE + name, timeout=60) as f:
                raw = f.read(3000000)
            check(sha(raw) == PINS[name], "Bad download")
            with p.open("xb") as f:
                f.write(raw)
        raw = p.read_bytes()
        check(sha(raw) == PINS[name], "Bad original")
        return raw.decode()

    names = sorted(json.loads(read("categories.json")))
    result = []
    for name in ["train.csv", "test.csv"]:
        data = csv.DictReader(io.StringIO(read(name), newline=None))
        result.append([(r["text"], names.index(r["category"])) for r in data])
    return names, *result


def from_parquet():
    result = []
    for part in ("train", "test"):
        table = pq.read_table(BANK / ("bank/" + part + "-00000-of-00001.parquet"))
        vocab = json.loads(table.schema.metadata[b"huggingface"])["info"]["features"]["label"][
            "names"
        ]
        check(len(vocab) == len(set(vocab)) == N, "Label order")
        data = table.to_pydict()
        result.append(
            [
                (t, sorted(vocab).index(vocab[l]))
                for t, l in zip(data["text"], data["label"], strict=True)
            ]
        )
    return sorted(vocab), *result


def layout(train, seed):
    a, b, forget = [], [], []
    for c in range(N):
        ids = [i for i, (_, label) in enumerate(train) if label == c]
        ids.sort(key=lambda i: sha(f"{seed}/{i}".encode()))
        cut = len(ids) // 5
        check(cut >= 2, "Class too small")
        b.extend(ids[:cut])
        a.extend(ids[cut:])
        forget.append(ids[0])
    check(sorted(a + b) == list(range(10003)) and len(set(forget)) == N, "Bad partition")
    return a, b, forget


def batches(ids, lengths, seed):
    rows = []
    for epoch in range(2):
        rng = random.Random(seed * 10 + epoch)
        seq = ids.copy()
        rng.shuffle(seq)
        seq.sort(key=lengths.__getitem__)
        blocks = [seq[i : i + 32] for i in range(0, len(seq), 32)]
        rng.shuffle(blocks)
        rows.extend(blocks)
    return rows


class Network(nn.Module):
    def __init__(self, base):
        super().__init__()
        self.base = base
        self.head = nn.Linear(768, N)

    def forward(self, x, mask):
        return self.head(self.base(input_ids=x, attention_mask=mask).pooler_output)


def run(seed, arm, folder):
    pins = verify({"bank", "bert"})
    names, train, test = get_original(folder, False) if arm == "refit" else from_parquet()
    check(len(train) == 10003 and len(test) == 3080 and len(names) == N, "Data size")
    check(not {r[0] for r in train} & {r[0] for r in test}, "Identical texts")
    check([y for _, y in test].count(0) == 40, "Test support")
    base, tok = load_model("bert")
    torch.manual_seed(seed)
    model = Network(base)
    params = sum(p.numel() for p in model.parameters() if p.requires_grad)
    check(params == SIZE and all(p.requires_grad for p in model.parameters()), "Model size")
    initial = model_hash(model)
    original_weights = [p.detach().clone() for p in model.parameters()]
    pair = (model, torch.optim.AdamW(model.parameters(), lr=4e-5, foreach=False))
    rows = train + test
    ids = tok([t for t, _ in rows], return_attention_mask=False, truncation=False)["input_ids"]
    lengths = list(map(len, ids))
    check(max(lengths) <= 512, "Sequence too long")
    x = nn.utils.rnn.pad_sequence([torch.tensor(r) for r in ids], batch_first=True)
    y = torch.tensor([c for _, c in rows])

    def overlap(features):
        known = set(features[: len(train)])
        return [i for i, f in enumerate(features[len(train) :]) if f in known]

    norm = overlap([" ".join(t.casefold().split()) for t, _ in rows])
    token = overlap(list(map(tuple, ids)))
    a, b, forget = layout(train, seed)
    drop = set(forget)
    check(not set(a) & drop and set(b) >= drop, "Bad checkpoint")
    prefix = batches(a, lengths, seed)
    suffix = batches(b, lengths, seed + 1)
    whole = prefix + suffix
    clean = [[i for i in row if i not in drop] for row in whole]
    more = sorted(a, key=lambda i: sha(f"continuation/{seed}/{i}".encode()))[:32]
    check(
        all(clean)
        and sorted(i for row in clean for i in row)
        == sorted((a + [j for j in b if j not in drop]) * 2),
        "Exposure mismatch",
    )
    result = dict(
        arm=arm,
        seed=seed,
        environment=dict(
            torch=torch.__version__,
            transformers=transformers.__version__,
            machine=platform.machine(),
            python=platform.python_version(),
        ),
        common=dict(
            pins=pins,
            code=sha(Path(__file__).read_bytes()),
            protocol=sha((ROOT / "benchmark/bank77.txt").read_bytes()),
            original=PINS,
            corpus=signature(rows),
            names=names,
            labels=[c for _, c in test],
            train_counts=[sum(label == c for _, label in train) for c in range(N)],
            excluded=forget,
            overlap_norm=norm,
            overlap_ids=token,
            train=len(train),
            test=len(test),
            prefix=len(a),
            suffix=len(b),
            prefix_steps=len(prefix),
            suffix_steps=len(suffix),
            max_tokens=max(lengths),
            tokens=signature(ids),
            schedule=signature(clean),
            continuation=more,
            trainable=params,
            init=signature(initial),
        ),
    )

    def step(pair, idx, number):
        m, opt = pair
        m.train()
        torch.manual_seed(100000 * seed + number)
        warm = len(whole) // 10
        rate = (
            4e-5 * min((number + 1) / warm, (len(whole) - number) / (len(whole) - warm))
            if number < len(whole)
            else 2e-5
        )
        opt.param_groups[0]["lr"] = rate
        opt.zero_grad(set_to_none=True)
        z = x[idx, : max(lengths[i] for i in idx)]
        loss = nn.functional.cross_entropy(m(z, z.ne(0).long()), y[idx])
        check(torch.isfinite(loss).item(), "Invalid loss")
        loss.backward()
        opt.step()
        opt.zero_grad(set_to_none=True)
        return loss.item()

    def fit(pair, schedule, start, end):
        now = time.perf_counter()
        for n in range(start, end):
            loss = step(pair, schedule[n], n)
            if n % 25 == 0 or n == end - 1:
                print(
                    seed,
                    arm,
                    n + 1,
                    end,
                    "loss",
                    round(loss, 4),
                    "seconds",
                    round(time.perf_counter() - now, 2),
                    flush=True,
                )
        return dict(
            steps=end - start,
            seconds=round(time.perf_counter() - now, 5),
            exposures=sum(map(len, schedule[start:end])),
        )

    @torch.no_grad()
    def observe(pair):
        m, opt = pair
        m.eval()
        order = sorted(range(len(train), len(rows)), key=lengths.__getitem__)
        out = torch.empty(len(test), N)
        for i in range(0, len(order), 64):
            idx = order[i : i + 64]
            z = x[idx, : max(lengths[j] for j in idx)]
            out[[j - len(train) for j in idx]] = m(z, z.ne(0).long())
        pred = out.argmax(1)
        check(len(opt.state) == 201, "Inactive parameters")
        report = dict(
            hash_state(pair),
            logits=digest(out),
            pred=pred.tolist(),
            correct=int((pred == y[len(train) :]).sum()),
        )
        print(arm, seed, "correct", report["correct"], flush=True)
        return report, out

    def coverage(pair):
        m, o = pair
        counts = [
            int(torch.count_nonzero(p.detach() != q))
            for p, q in zip(m.parameters(), original_weights, strict=True)
        ]
        check(
            len(counts) == 201
            and min(counts) > 0
            and all(int(s["step"]) == len(whole) for s in o.state.values()),
            "Frozen parameters",
        )
        return dict(changed=sum(counts), tensors=len(counts), layers=len(m.base.encoder.layer))

    print(arm, seed, params, len(a), len(b), len(whole), len(norm), len(token), flush=True)
    cut = len(prefix)
    if arm == "repair":
        result["prefix_cost"] = fit(pair, whole, 0, cut)
        result["checkpoint"] = hash_state(pair)
        repaired = copy.deepcopy(pair)
        result["old_cost"] = fit(pair, whole, cut, len(whole))
        result["original"], _ = observe(pair)
        result["base_coverage"] = coverage(pair)
        result["fit"] = fit(repaired, clean, cut, len(whole))
    else:
        result["prefix_cost"] = fit(pair, clean, 0, cut)
        result["checkpoint"] = hash_state(pair)
        repaired = pair
        result["fit"] = fit(repaired, clean, cut, len(whole))
    result["coverage"] = coverage(repaired)
    result["now"], scores = observe(repaired)
    if arm == "repair":
        pair[0].load_state_dict(repaired[0].state_dict())
        result["stale_now"], stale = observe(pair)
        check(torch.equal(scores, stale), "Weight control")
        step(pair, more, len(whole))
        result["stale_next"], bad = observe(pair)
    step(repaired, more, len(whole))
    result["next"], future = observe(repaired)
    if arm == "repair":
        result["stale_gap"] = float((bad - future).abs().max())
    return result


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, choices=[13, 37, 71], required=True)
    ap.add_argument("--arm", choices=["refit", "repair"], required=True)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--original", type=Path, default=Path.home() / ".cache/erasemap/polyai")
    ap.add_argument("--download", action="store_true")
    args = ap.parse_args()
    if args.download:
        get_original(args.original, True)
    torch.set_num_threads(4)
    torch.use_deterministic_algorithms(True)
    check(not args.output.exists(), "New file required")
    with args.output.open("x") as dest:
        json.dump(
            run(args.seed, args.arm, args.original), dest, allow_nan=False, separators=(",", ":")
        )
        dest.write("\n")
