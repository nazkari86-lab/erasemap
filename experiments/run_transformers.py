"""Pinned neural replay study. All model files are read locally with safetensors."""

import argparse
import copy
import hashlib
import json
import platform
import random
import time
from pathlib import Path
from statistics import median

import pyarrow.parquet as pq
import safetensors
import torch
import transformers
from safetensors.torch import load_file
from torch import nn
from transformers import BertConfig, BertModel, BertTokenizer

from scripts.text_inputs import CACHE, sources

BASE = Path(__file__).resolve().parents[1] / "benchmark"
SEEDS = (13, 37, 71)
clock = time.perf_counter


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def same(a, b):
    if type(a) is not type(b):
        return False
    if isinstance(a, torch.Tensor):
        return a.dtype == b.dtype and torch.equal(a, b) and torch.isfinite(a).all().item()
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(same(v, b[k]) for k, v in a.items())
    if isinstance(a, (list, tuple)):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b, strict=True))
    return a == b


def checkpoint(model, opt):
    return copy.deepcopy((model.state_dict(), opt.state_dict()))


class Classifier(nn.Module):
    def __init__(self, base):
        super().__init__()
        self.bert = base
        self.fc = nn.Linear(base.config.hidden_size, 12)

    def forward(self, words, mask):
        y = self.bert(input_ids=words, attention_mask=mask)
        return self.fc(y.pooler_output)


def network(path):
    config = BertConfig.from_json_file(path / "config.json")
    model = BertModel(config)
    all_weights = load_file(path / "model.safetensors")
    weights = {
        k.removeprefix("bert."): v
        for k, v in all_weights.items()
        if not k.startswith("cls.") and k != "embeddings.position_ids"
    }
    model.load_state_dict(weights, strict=True)
    return model


def batches(ids, size):
    return [ids[i : i + size] for i in range(0, len(ids), size)]


def metrics(logits, truth):
    p = logits.argmax(1)
    n = logits.shape[1]
    m = torch.bincount(truth * n + p, minlength=n * n).reshape(n, n)
    return dict(
        correct=int((p == truth).sum()),
        accuracy=round((p == truth).double().mean().item(), 6),
        macro_f1=round(
            (2 * m.diag().double() / (m.sum(0) + m.sum(1)).clamp_min(1)).mean().item(), 6
        ),
    )


def compare(estimate, ref):
    if not torch.isfinite(estimate).all():
        raise ValueError("Nonfinite logits")
    return dict(
        top1=int((estimate.argmax(1) != ref.argmax(1)).sum()),
        gap=float((estimate - ref).abs().max()),
    )


class Trial:
    def __init__(self, path, kind):
        t = clock()
        self.tiny = kind == "tiny"
        self.n = 12 if self.tiny else 77
        self.size = 24 if self.tiny else 64
        self.epochs = 4 if self.tiny else 12
        self.parts = 1 if self.tiny else 4
        self.lr = 0.0002 if self.tiny else 0.004

        def read(split):
            data = pq.read_table(path / "bank" / f"{split}-00000-of-00001.parquet").to_pydict()
            return [(x, y) for x, y in zip(data["text"], data["label"], strict=True) if y < self.n]

        samples, test = read("train"), read("test")
        if set(x for x, _ in samples) & set(x for x, _ in test):
            raise ValueError("Exact overlap")
        self.blocks = [[] for _ in range(4)]
        self.targets = [[] for _ in range(5)]
        self.update = []
        train = []
        for y in range(self.n):
            group = sorted(
                (row for row in samples if row[1] == y),
                key=lambda r: hashlib.sha256(r[0].encode()).digest(),
            )
            data = group[:48] if self.tiny else group[:-4]
            later = group[48:56] if self.tiny else group[-4:]
            if self.tiny and len(later) != 8:
                raise ValueError("Not enough examples")
            start = len(train)
            train += data + later
            self.update.extend(range(start + len(data), len(train)))
            for j in range(4):
                ids = (
                    list(range(start + j * 12, start + j * 12 + 12))
                    if self.tiny
                    else list(range(start + j, start + len(data), 4))
                )
                self.blocks[j].extend(ids)
                self.targets[j].append(ids[0])
                if j == y % 4:
                    self.targets[-1].append(ids[1])
        random.Random(1103).shuffle(self.update)
        self.test = list(range(len(train), len(train) + len(test)))
        self.y = torch.tensor([y for _, y in train + test])
        tok = BertTokenizer(vocab=str(path / kind / "vocab.txt"), do_lower_case=True)
        encoded = tok(
            [x for x, _ in train + test],
            truncation=True,
            padding="max_length",
            max_length=32 if self.tiny else 64,
            return_tensors="pt",
        )
        self.input = (encoded["input_ids"], encoded["attention_mask"])
        base = network(path / kind).eval()
        self.base_size = sum(p.numel() for p in base.parameters())
        if self.tiny:
            self.base = base
        else:
            chunks = []
            with torch.no_grad():
                for words, mask in zip(*(t.split(96) for t in self.input), strict=True):
                    v = base(input_ids=words, attention_mask=mask).last_hidden_state
                    pooled = (v * mask[:, :, None]).sum(1) / mask.sum(1, keepdim=True)
                    chunks.append(nn.functional.normalize(pooled, dim=1))
            self.input = (torch.cat(chunks),)
        self.init_ms = (clock() - t) * 1000

    def model(self, part, state=None):
        torch.manual_seed(1000 * self.seed + part)
        m = (
            Classifier(copy.deepcopy(self.base))
            if self.tiny
            else nn.Sequential(nn.Linear(384, 256), nn.ReLU(), nn.Linear(256, self.n))
        )
        o = torch.optim.AdamW(m.parameters(), lr=self.lr, foreach=False, weight_decay=0.01)
        if state is not None:
            m.load_state_dict(state[0])
            o.load_state_dict(copy.deepcopy(state[1]))
        return m, o

    def learn(self, pair, ids, block, deleted, epochs):
        m, opt = pair
        m.train()
        steps = 0
        for epoch in range(epochs):
            number = (self.seed * 100 + block) * 100 + epoch
            perm = list(ids)
            random.Random(number).shuffle(perm)
            for b, batch in enumerate(batches(perm, self.size)):
                keep = [i for i in batch if i not in deleted]
                if not keep:
                    continue
                # Randomness belongs to the original step, including dropout, not to the caller.
                torch.manual_seed(100000 * number + b)
                opt.zero_grad(set_to_none=True)
                loss = nn.functional.cross_entropy(m(*(x[keep] for x in self.input)), self.y[keep])
                loss.backward()
                opt.step()
                steps += 1
        opt.zero_grad(set_to_none=True)
        return steps

    def fit(self, deleted, original=False):
        parts = []
        steps = 0
        start = 0
        affected = {b for b, ids in enumerate(self.blocks) if deleted.intersection(ids)}
        if self.tiny:
            if original:
                start = min(affected)
            pair = self.model(0, self.cuts[start] if start else None)
            for b in range(start, 4):
                if not deleted and b:
                    self.cuts[b] = checkpoint(*pair)
                steps += self.learn(pair, self.blocks[b], b, deleted, self.epochs)
            parts = [pair]
        else:
            for i, ids in enumerate(self.blocks):
                if original and i not in affected:
                    parts.append(self.model(i, self.saved[i]))
                else:
                    pair = self.model(i)
                    steps += self.learn(pair, ids, i, deleted, self.epochs)
                    parts.append(pair)
        return parts, steps

    def resume(self, parts):
        for i, pair in enumerate(parts):
            self.learn(pair, self.update[i :: self.parts], 10 + i, set(), 1)

    @torch.no_grad()
    def logits(self, parts):
        scores = []
        for m, _ in parts:
            m.eval()
            scores.append(
                torch.cat([m(*(x[idx] for x in self.input)) for idx in batches(self.test, 96)])
            )
        return torch.stack(scores).mean(0)

    def run(self, seed):
        self.seed = seed
        self.cuts = {}
        t = clock()
        base, _ = self.fit(set())
        self.saved = [checkpoint(*pair) for pair in base]
        self.trainable = sum(p.numel() for m, _ in base for p in m.parameters() if p.requires_grad)
        fit_ms = (clock() - t) * 1000
        old = self.logits(base)
        self.resume(base)
        old_next = self.logits(base)
        del base
        rows = []
        for b, ids in enumerate(self.targets):
            row = dict(seed=seed, request=b, removed=len(ids))
            deleted = set(ids)
            if len(deleted) != self.n or deleted.intersection(self.update):
                raise ValueError("Invalid request")
            variants = {}
            for name in ["repair", "full"] if (b + SEEDS.index(seed)) % 2 else ["full", "repair"]:
                t = clock()
                parts, steps = self.fit(deleted, original=name == "repair")
                row[name + "_ms"] = round((clock() - t) * 1000, 3)
                row[name + "_steps"] = steps
                variants[name] = parts
            t = clock()
            full, repair = variants["full"], variants["repair"]
            stale = []
            altered = 0
            for i, (m, opt) in enumerate(full):
                weights, optimizer = checkpoint(m, opt)
                bad = copy.deepcopy(self.saved[i][1])
                # Keep the clean step count. Replace only first and second moments.
                for key, v in optimizer["state"].items():
                    for field in ("exp_avg", "exp_avg_sq"):
                        v[field] = bad["state"][key][field]
                altered += int(not same(optimizer, opt.state_dict()))
                stale.append(self.model(i, (weights, optimizer)))
            if not altered:
                raise ValueError("Stale state indistinguishable")
            row["altered_parts"] = altered
            for phase in ("now", "next"):
                if phase == "next":
                    for branch in (full, repair, stale):
                        self.resume(branch)
                expected = self.logits(full)
                output = self.logits(repair)
                injected = self.logits(stale)
                match = all(
                    same(a.state_dict(), c.state_dict()) and same(o.state_dict(), p.state_dict())
                    for (a, o), (c, p) in zip(full, repair, strict=True)
                )
                row[phase] = dict(
                    exact_state=match,
                    repair=compare(output, expected),
                    stale=compare(injected, expected),
                    untouched=compare(old if phase == "now" else old_next, expected),
                    utility=metrics(expected, self.y[self.test]),
                )
                if (
                    not match
                    or not same(output, expected)
                    or (phase == "now"
                    and not same(injected, expected))
                ):
                    raise ValueError(f"Replay mismatch {seed} {b} {phase}")
            row["verification_and_controls_ms"] = round((clock() - t) * 1000, 3)
            rows.append(row)
            print(
                "seed",
                seed,
                b,
                row["next"]["stale"],
                row["now"]["utility"],
                row["repair_ms"],
                row["full_ms"],
                flush=True,
            )
        return dict(
            seed=seed,
            initial_ms=round(fit_ms, 3),
            original=metrics(old, self.y[self.test]),
            trials=rows,
        )

    def study(self):
        runs = [self.run(s) for s in SEEDS]
        return dict(
            classes=self.n,
            train=sum(map(len, self.blocks)),
            test=len(self.test),
            future=len(self.update),
            base_parameters=self.base_size,
            trainable=self.trainable,
            preparation_ms=round(self.init_ms, 3),
            runs=runs,
        )


def summarize(study):
    rows = [x for r in study["runs"] for x in r["trials"]]
    return dict(
        trials=len(rows),
        exact_both=sum(
            all(x[k]["exact_state"] and x[k]["repair"]["gap"] == 0 for k in ("now", "next"))
            for x in rows
        ),
        stale_changes=sum(x["next"]["stale"]["top1"] > 0 for x in rows),
        stale_logits=sum(x["next"]["stale"]["gap"] > 0 for x in rows),
        stale_range=[f(x["next"]["stale"]["top1"] for x in rows) for f in (min, max)],
        repair_steps=sum(x["repair_steps"] for x in rows),
        full_steps=sum(x["full_steps"] for x in rows),
        repair_ms=median(x["repair_ms"] for x in rows),
        full_ms=median(x["full_ms"] for x in rows),
        repaired_acc=round(sum(x["now"]["utility"]["accuracy"] for x in rows) / len(rows), 6),
        baseline_acc=round(
            sum(x["original"]["accuracy"] for x in study["runs"]) / len(study["runs"]), 6
        ),
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--model", choices=("tiny", "mini"), required=True)
    cli.add_argument("--cache", type=Path, default=CACHE)
    cli.add_argument("--output", type=Path, required=True)
    args = cli.parse_args()
    if args.output.exists():
        raise SystemExit("Use a new output path")
    torch.set_num_threads(3)
    torch.use_deterministic_algorithms(True)
    pins = sources(args.cache)
    info = dict(
        pins=pins,
        protocol=digest(BASE / "transformers.txt"),
        code=digest(Path(__file__)),
        python=platform.python_version(),
        machine=platform.machine(),
        torch=torch.__version__,
        transformers=transformers.__version__,
        safetensors=safetensors.__version__,
    )
    result = Trial(args.cache, args.model).study()
    out = dict(model=args.model, info=info, study=result, summary=summarize(result))
    print(out["summary"])
    with args.output.open("x") as stream:
        json.dump(out, stream, indent=2, allow_nan=False)
        stream.write("\n")
