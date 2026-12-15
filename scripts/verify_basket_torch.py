"""Rebuild the sparse recommendation model on CPU using actual PyTorch Adam and .state_dict()."""

import argparse
import copy
import gzip
import hashlib
import io
import json
import statistics
import time
from pathlib import Path

import torch
from torch import nn

from erasemap.basket import DATA, SEED, SPLIT
from erasemap.row_replay import execute, layout, plan

ROOT = Path(__file__).resolve().parents[1]


def inputs(name):
    from importlib.resources import files

    raw = gzip.decompress(files("erasemap").joinpath(f"basket-{name}.csv.gz").read_bytes())
    if hashlib.sha256(raw).hexdigest() != DATA[name]:
        raise ValueError("Data mismatch")
    stream = []
    for line in raw.decode().splitlines():
        owner, i, j = map(int, line.split(","))
        k = int(hashlib.sha256(f"negative:{i}/{j}".encode()).hexdigest()[:4], 16) % 4096
        while k == i or k == j:
            k = (k + 1) % 4096
        stream.append((owner, (i, 4096 + j, 4096 + k)))
    return stream


def init(r):
    token = hashlib.sha256(f"basket/1/{SEED}/{r}".encode()).digest()
    w = torch.tensor(list(token[:8]), dtype=torch.float64)
    return (
        (w - 127.5) / 1024,
        torch.zeros((), dtype=torch.float32),
        torch.zeros_like(w),
        torch.zeros_like(w),
    )


def fingerprint(state):
    h = hashlib.sha256()
    for r in sorted(state):
        h.update(r.to_bytes(2, "big"))
        for value in state[r]:
            h.update(value.detach().numpy().tobytes())
    return h.hexdigest()


def score(rows):
    a, b, c = rows
    return torch.dot(a, b - c)


class Trainer:
    def __init__(self, keys):
        self.rows = {r: nn.Parameter(init(r)[0]) for r in keys}
        self.opt = torch.optim.Adam(self.rows.values(), lr=0.02, foreach=False)
        for r in self.rows:
            self.set(r, init(r))

    def set(self, r, value):
        w, t, m, v = value
        p = self.rows[r]
        with torch.no_grad():
            p.copy_(w)
        self.opt.state[p] = dict(step=t.clone(), exp_avg=m.clone(), exp_avg_sq=v.clone())

    def read(self, r):
        p = self.rows[r]
        state = self.opt.state[p]
        return (
            p.detach().clone(),
            state["step"].clone(),
            state["exp_avg"].clone(),
            state["exp_avg_sq"].clone(),
        )

    def step(self, rows):
        params = [self.rows[r] for r in rows]
        for p in params:
            p.grad = None
        torch.nn.functional.softplus(-score(params)).backward()
        # Restrict a step to touched Parameters. One independent Adam clock per Parameter.
        # Do not change the order or membership used to read/write the whole optimizer.
        whole = self.opt.param_groups[0]["params"]
        try:
            self.opt.param_groups[0]["params"] = params
            self.opt.step()
        finally:
            self.opt.param_groups[0]["params"] = whole

    def all(self):
        return {r: self.read(r) for r in self.rows}


def scores(state, test):
    weights = {r: v[0] for r, v in state.items()}
    for rows in test:
        for r in rows:
            if r not in weights:
                weights[r] = init(r)[0]
    return torch.stack([score([weights[r] for r in rows]) for rows in test])


def diagnostic(clean, old_opt, keys, future, tests):
    trainer = Trainer(keys)
    for key in keys:
        trainer.set(key, clean[key])
    truth = scores(clean, tests)
    trainer.step(future)
    target = trainer.all()
    reference = scores(target, tests)
    out = {}
    for name in ("stale", "reset"):
        model = Trainer(keys)
        if name == "stale":
            # Only read the file we just created in this process.
            saved = torch.load(io.BytesIO(old_opt), map_location="cpu", weights_only=True)
            model.opt.load_state_dict(saved)
        with torch.no_grad():
            for r in keys:
                model.rows[r].copy_(clean[r][0])
        before = model.all()
        if not torch.equal(scores(before, tests), truth):
            raise ValueError("Weights changed when loading the optimizer")
        model.step(future)
        resumed = model.all()
        got = scores(resumed, tests)
        out[name] = dict(
            state_diff=fingerprint(before) != fingerprint(clean),
            after_diff=fingerprint(resumed) != fingerprint(target),
            rows=sum(not torch.equal(resumed[r][0], target[r][0]) for r in future),
            changed=int((got != reference).sum()),
            flips=int(((got > 0) != (reference > 0)).sum()),
        )
    return out, fingerprint(target)


def run(source):
    stream = inputs(source)
    events = tuple(rows for _, rows in stream[:SPLIT])
    owners = sorted({who for who, _ in stream[:SPLIT]})
    keys = sorted({r for e in events for r in e})
    trainer = Trainer(keys)
    cache = {}
    for i, rows in enumerate(events):
        trainer.step(rows)
        for r in rows:
            cache[i, r] = trainer.read(r)
    buf = io.BytesIO()
    torch.save(copy.deepcopy(trainer.opt.state_dict()), buf)
    old_opt = buf.getvalue()
    full = layout(events, 1)
    if full != cache.keys():
        raise ValueError("Cache missing entries")
    results = []
    times = []
    for k in range(16):
        owner = owners[k * (len(owners) - 1) // 15]
        skipped = frozenset(i for i in range(SPLIT) if stream[i][0] == owner)
        tests = [e for u, e in stream[SPLIT:] if u != owner]
        start = time.perf_counter()
        # Scratch refit uses chronological iteration with no planner or cached inputs.
        baseline = Trainer(keys)
        for i, rows in enumerate(events):
            if i not in skipped:
                baseline.step(rows)
        expected = baseline.all()
        reference = fingerprint(expected)
        mid = time.perf_counter()
        # Restore immutable row snapshots into a 3-Parameter worker, one update at a time.
        worker = Trainer(range(3))
        spec = plan(events, skipped, full)

        def advance(i, values, skip=skipped, active=worker):
            if i in skip:
                raise ValueError("Read deleted event")
            for j, x in enumerate(values):
                active.set(j, x)
            active.step(range(3))
            return tuple(active.read(j) for j in range(3))

        fresh = execute(events, spec, init, advance, cache.__getitem__)
        actual = fingerprint(fresh)
        done = time.perf_counter()
        if reference != actual:
            raise ValueError("Restored optimizer differs")
        times.append((mid - start, done - mid))
        allowed = next(i for i in range(SPLIT) if i not in skipped)
        future = events[spec.affected[0] if spec.affected else allowed]
        controls, target = diagnostic(expected, old_opt, keys, future, tests)
        for j, r in enumerate(future):
            worker.set(j, fresh[r])
        worker.step(range(3))
        continued = fresh | {r: worker.read(j) for j, r in enumerate(future)}
        if fingerprint(continued) != target:
            raise ValueError("Future step differs")
        results.append(
            dict(
                id=owner,
                events=len(spec.replay),
                clean=reference,
                restored=actual,
                continued=target,
                test_size=len(tests),
                **controls,
            )
        )
        print(source, owner, len(spec.replay), controls["stale"], flush=True)
    print(
        "Supplementary single-process seconds, cold trainer vs cached, setup asymmetric",
        [round(statistics.median(t), 5) for t in zip(*times, strict=True)],
        flush=True,
    )
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--output", type=Path)
    group.add_argument("--check", type=Path)
    args = parser.parse_args()
    torch.set_num_threads(1)
    torch.use_deterministic_algorithms(True)
    with (ROOT / "benchmark/results/row-replay-v1.json").open() as f:
        data = json.load(f)
    out = {}
    for source in sorted(DATA):
        out[source] = run(source)
        for row, claim in zip(out[source], data["results"][source]["checks"], strict=True):
            assert (row["id"], row["events"], row["test_size"]) == (
                claim["owner"],
                claim["replay"],
                claim["test_size"],
            )
    if args.output:
        with args.output.open("x", encoding="utf-8") as f:
            json.dump(dict(torch=str(torch.__version__), results=out), f, sort_keys=True, indent=2)
            f.write("\n")
    elif out != json.loads(args.check.read_bytes())["results"]:
        raise SystemExit("Results differ from recorded CPU execution")
    print("CPU PyTorch", torch.__version__, "32 exact continuations")
