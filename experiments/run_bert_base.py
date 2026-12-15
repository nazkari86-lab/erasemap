"""CPU full-parameter deletion replay. No adapters, model downloads or remote code."""

import argparse
import copy
import gc
import hashlib
import json
import platform
import time
from pathlib import Path

import pyarrow.parquet as pq
import torch
import transformers
from torch import nn

from scripts.large_inputs import BANK, ROOT, load_model, verify

SEEDS = (13, 37, 71)
clock = time.perf_counter


def digest(tensor):
    value = tensor.detach().contiguous()
    if value.is_floating_point() and not torch.isfinite(value).all():
        raise ValueError("Nonfinite state")
    return hashlib.sha256(value.numpy().tobytes()).hexdigest()


def model_hash(model):
    return {k: digest(v) for k, v in model.state_dict().items()}


def hash_state(pair):
    m, o = pair
    state = o.state_dict()
    h = {
        str(i): {k: digest(v) for k, v in entries.items()} for i, entries in state["state"].items()
    }

    def summary(items):
        return hashlib.sha256(json.dumps(items, sort_keys=True).encode()).hexdigest()

    return dict(weights=summary(model_hash(m)), optimizer=summary([h, state["param_groups"]]))


class Task(nn.Module):
    def __init__(self, base):
        super().__init__()
        self.base = base
        self.head = nn.Linear(768, 4)

    def forward(self, words, mask):
        return self.head(self.base(input_ids=words, attention_mask=mask).pooler_output)


class Replay:
    def __init__(self, seed):
        self.seed = seed
        base, tok = load_model("bert")
        torch.manual_seed(seed)
        self.template = Task(base)
        self.initial = model_hash(self.template)

        def split(tag):
            data = pq.read_table(BANK / "bank" / (tag + "-00000-of-00001.parquet")).to_pydict()
            return [(x, y) for x, y in zip(data["text"], data["label"], strict=True) if y < 4]

        train, test = split("train"), split("test")
        rows = []
        for y in range(4):
            group = sorted(
                (r for r in train if r[1] == y),
                key=lambda r: hashlib.sha256(r[0].encode()).digest(),
            )
            rows.extend(group[:36])
        if len(rows) != 144 or {x for x, _ in test} & {x for x, _ in rows}:
            raise ValueError("Bad split")
        self.test = list(range(len(rows), len(rows) + len(test)))
        self.more = [y * 36 + j for j in range(32, 36) for y in range(4)]
        self.batches = [
            [y * 36 + j for j in range(4 * i, 4 * i + 4) for y in range(4)] for i in range(8)
        ]
        rows += test
        self.y = torch.tensor([r[1] for r in rows])
        data = tok(
            [r[0] for r in rows],
            truncation=True,
            max_length=32,
            padding="max_length",
            return_tensors="pt",
        )
        self.x = (data["input_ids"], data["attention_mask"])
        self.count = sum(p.numel() for p in self.template.parameters() if p.requires_grad)
        if self.count < 100_000_000:
            raise ValueError("Not full scale")

    def fresh(self):
        m = copy.deepcopy(self.template)
        return m, torch.optim.AdamW(m.parameters(), lr=4e-5, foreach=False)

    def step(self, pair, ids, step):
        torch.manual_seed(self.seed * 100 + step)
        m, opt = pair
        m.train()
        opt.zero_grad(set_to_none=True)
        loss = nn.functional.cross_entropy(m(*(x[ids] for x in self.x)), self.y[ids])
        loss.backward()
        opt.step()
        opt.zero_grad(set_to_none=True)

    def train(self, pair, start, end, deleted):
        steps = 0
        for block in range(start, end):
            for epoch in range(2):
                for j in range(2):
                    batch = self.batches[block * 2 + (j ^ epoch)]
                    keep = [i for i in batch if i not in deleted]
                    if keep:
                        self.step(pair, keep, block * 4 + epoch * 2 + j)
                        steps += 1
        return steps

    @torch.no_grad()
    def eval(self, pair):
        m = pair[0].eval()
        return torch.cat([m(*(x[i : i + 32] for x in self.x)) for i in self.test[::32]])

    def observe(self, pair):
        logits = self.eval(pair)
        return dict(
            hash_state(pair),
            logits=digest(logits),
            correct=int((logits.argmax(1) == self.y[self.test]).sum()),
        ), logits

    def trial(self, request, prefix, stale, baseline):
        start = request if request < 4 else 0
        ids = [y * 36 + (8 * request if request < 4 else 8 * y + 1) for y in range(4)]
        row = dict(request=request, removed_indices=ids)
        obs = {}
        for arm in (
            ["repair", "full"] if (request + SEEDS.index(self.seed)) % 2 else ["full", "repair"]
        ):
            gc.collect()
            t = clock()
            reuse = arm == "repair" and start > 0
            pair = copy.deepcopy(prefix) if reuse else self.fresh()
            steps = self.train(pair, start if reuse else 0, 4, set(ids))
            elapsed = clock() - t
            t = clock()
            cur, output = self.observe(pair)
            audit = clock() - t
            self.step(pair, self.more, 80)
            after, next_output = self.observe(pair)
            row[arm] = dict(
                steps=steps,
                seconds=round(elapsed, 5),
                inspection_s=round(audit, 5),
                now=cur,
                next=after,
            )
            obs[arm] = (output, next_output)
            del pair
        # Recreate the clean weights separately. Only stale moments will be introduced.
        pair = copy.deepcopy(prefix) if start else self.fresh()
        self.train(pair, start, 4, set(ids))
        if hash_state(pair) != {k: row["full"]["now"][k] for k in ("weights", "optimizer")}:
            raise ValueError("Control failed to reconstruct clean checkpoint")
        opt = pair[1]
        for param, bad in zip(pair[0].parameters(), stale, strict=True):
            for field, b in zip(("exp_avg", "exp_avg_sq"), bad, strict=True):
                opt.state[param][field].copy_(b)
        wrong = hash_state(pair)
        before = self.eval(pair)
        self.step(pair, self.more, 80)
        future = self.eval(pair)
        del pair
        full, nxt = obs["full"]

        def compare(x, y):
            return dict(
                classes=int((x.argmax(1) != y.argmax(1)).sum()), max_gap=float((x - y).abs().max())
            )

        row["no_action"] = compare(full, baseline)
        row["stale_now"] = compare(full, before)
        row["stale_next"] = compare(nxt, future)
        row["stale_state"] = wrong
        row["exact"] = all(row["full"][s] == row["repair"][s] for s in ("now", "next"))
        if (
            not row["exact"]
            or not torch.equal(before, full)
            or wrong["optimizer"] == row["full"]["now"]["optimizer"]
        ):
            raise ValueError(f"State or control failed in {request}")
        return row

    def run(self):
        base = self.fresh()
        self.train(base, 0, 4, set())
        _, o = base
        stale = [(o.state[p]["exp_avg"], o.state[p]["exp_avg_sq"]) for p in base[0].parameters()]
        touched = sum(
            int(torch.count_nonzero(p.data != v))
            for p, v in zip(base[0].parameters(), self.template.parameters(), strict=True)
        )
        updated_tensors = sum(digest(p) != self.initial[k] for k, p in base[0].named_parameters())
        memory = sum(x.numel() * x.element_size() for a in stale for x in a) + self.count * 4
        logits = self.eval(base)
        nstates = len(o.state)
        if not all(int(v["step"]) == 16 for v in o.state.values()) or nstates != len(
            list(base[0].parameters())
        ):
            raise ValueError("Frozen or disconnected parameter")
        del base, o
        print(self.seed, self.count, nstates, touched, flush=True)
        trials = []
        prefix = None
        for request in [0, 4, 1, 2, 3]:
            if request in (1, 2, 3):
                if request == 1:
                    prefix = self.fresh()
                self.train(prefix, request - 1, request, set())
            row = self.trial(request, prefix, stale, logits)
            print(
                self.seed,
                request,
                row["exact"],
                row["full"]["seconds"],
                row["repair"]["seconds"],
                row["stale_next"],
                flush=True,
            )
            trials.append(row)
        return dict(
            seed=self.seed,
            trainable=self.count,
            optimizer_tensors=nstates,
            changed_tensors=updated_tensors,
            changed_scalars=touched,
            state_bytes_excluding_steps=memory,
            train=128,
            test=len(self.test),
            future=len(self.more),
            base_correct=int((logits.argmax(1) == self.y[self.test]).sum()),
            trials=sorted(trials, key=lambda r: r["request"]),
        )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, required=True, choices=SEEDS)
    ap.add_argument("--output", type=Path, required=True)
    args = ap.parse_args()
    if args.output.exists():
        raise SystemExit("Use a new output path")
    torch.set_num_threads(3)
    torch.use_deterministic_algorithms(True)
    report = dict(
        pins=verify({"bank", "bert"}),
        machine=platform.machine(),
        torch=torch.__version__,
        python=platform.python_version(),
        transformers=transformers.__version__,
        code=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        protocol=hashlib.sha256((ROOT / "benchmark/large10.txt").read_bytes()).hexdigest(),
    )
    study = Replay(args.seed).run()
    with args.output.open("x") as f:
        json.dump(dict(report, study=study), f, indent=2, allow_nan=False)
        f.write("\n")
