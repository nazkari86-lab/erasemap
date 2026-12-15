"""Two opposite-gradient branches from one checkpoint. No model is deployed."""

import argparse
import json
from pathlib import Path

import torch

from experiments.run_transformers import BASE, SEEDS, Trial, checkpoint, digest, same
from scripts.text_inputs import CACHE, sources

FIELDS = {"first": ("exp_avg",), "second": ("exp_avg_sq",), "both": ("exp_avg", "exp_avg_sq")}


def fork(trial, part, state, sign):
    model, opt = trial.model(part, state)
    for p in model.parameters():
        p.grad = torch.full_like(p, sign * 0.001)
    opt.step()
    return model.state_dict()


def check_parts(trial, reference, candidate):
    changes = {name: [0, 0] for name in ["repair", *FIELDS]}
    for i, (ref, repaired) in enumerate(zip(reference, candidate, strict=True)):
        clean = checkpoint(*ref)
        fixed = checkpoint(*repaired)
        if not same(clean, fixed):
            raise ValueError("Unrepaired state")
        for branch, sign in enumerate([1, -1]):
            expected = fork(trial, i, clean, sign)
            for name, fields in {"repair": (), **FIELDS}.items():
                altered = fixed if not fields else checkpoint(*ref)
                for key, v in altered[1]["state"].items():
                    for field in fields:
                        v[field] = trial.saved[i][1]["state"][key][field]
                actual = fork(trial, i, altered, sign)
                for key, val in actual.items():
                    if not torch.isfinite(val).all() or not torch.isfinite(expected[key]).all():
                        raise ValueError("Invalid comparison")
                    changes[name][branch] += int(torch.count_nonzero(val != expected[key]))
    return changes


def repeat(cache, kind):
    trial = Trial(cache, kind)
    outcomes = []
    for seed in SEEDS:
        trial.seed = seed
        trial.cuts = {}
        base, _ = trial.fit(set())
        trial.saved = [checkpoint(*p) for p in base]
        del base
        for i, ids in enumerate(trial.targets):
            full, _ = trial.fit(set(ids))
            replay, _ = trial.fit(set(ids), original=True)
            counts = check_parts(trial, full, replay)
            outcomes.append(dict(seed=seed, request=i, changed_parameters=counts))
            print(kind, seed, i, counts, flush=True)
    return outcomes


def controls():
    def update(w, grad, v):
        p = torch.nn.Parameter(torch.tensor([w], dtype=torch.float32))
        opt = torch.optim.AdamW([p], lr=0.001, weight_decay=0.0, foreach=False)
        opt.state[p] = dict(
            step=torch.tensor(1.0), exp_avg=torch.zeros_like(p), exp_avg_sq=torch.full_like(p, v)
        )
        p.grad = torch.full_like(p, grad)
        opt.step()
        return p.item()

    return {
        label: [[update(w, g, v) for v in (0.0, 1.0)] for g in (0.0, 0.001, -0.001)]
        for label, w in (("ordinary", 1.0), ("rounded", 1e8))
    }


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--cache", type=Path, default=CACHE)
    cli.add_argument("--output", type=Path)
    args = cli.parse_args()
    torch.set_num_threads(3)
    torch.use_deterministic_algorithms(True)
    out = dict(
        pins=sources(args.cache),
        torch=torch.__version__,
        protocol=digest(BASE / "paired_adam.txt"),
        code=digest(Path(__file__)),
        trainer=digest(Path(__file__).with_name("run_transformers.py")),
        controls=controls(),
        rows={k: repeat(args.cache, k) for k in ("tiny", "mini")},
    )
    if args.output:
        with args.output.open("x") as f:
            json.dump(out, f, indent=2, allow_nan=False)
            f.write("\n")
    elif out != json.loads((BASE / "results/paired_adam.json").read_text()):
        raise SystemExit("Different observations or environment")
