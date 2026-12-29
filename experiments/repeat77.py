"""Technical repeat after observed mismatches. Read the pinned random77 reports first."""

import argparse
import copy
import json
import os
from pathlib import Path

import torch

from experiments import random77 as trial

load = trial.load_model


def ordinary_storage(kind):
    model, tokenizer = load(kind)
    return copy.deepcopy(model), tokenizer


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, choices=trial.SEEDS, required=True)
    ap.add_argument("--mode", choices=trial.MODES, required=True)
    ap.add_argument("--arm", choices=("repair", "refit"), required=True)
    ap.add_argument("--output", type=Path, required=True)
    args = ap.parse_args()
    torch.set_num_threads(1)
    torch.set_num_interop_threads(1)
    torch.use_deterministic_algorithms(True)
    trial.check(torch.get_num_threads() == torch.get_num_interop_threads() == 1, "Thread controls")
    trial.check(
        all(os.environ[key] == "1" for key in ("OMP_NUM_THREADS", "MKL_NUM_THREADS")), "Pool"
    )
    path = trial.D / f"random-{args.mode}-{args.seed}" / f"{args.arm}.json"
    first = json.loads(path.read_bytes())["common"]
    trial.load_model = ordinary_storage
    try:
        result = trial.run(args.seed, args.mode, args.arm, Path.home() / ".cache/erasemap/polyai")
    finally:
        trial.load_model = load
    for k, v in first.items():
        if k not in ("code", "draw_code"):
            trial.check(result["common"][k] == v, "Changed protocol: " + k)
    result["technical"] = {
        "trainer": trial.sha(Path(__file__).read_bytes()),
        "protocol": trial.sha((trial.D / "repeat.md").read_bytes()),
        "threads": torch.get_num_threads(),
        "interop": torch.get_num_interop_threads(),
        "cpu": torch.backends.cpu.get_cpu_capability(),
    }
    with args.output.open("x") as out:
        json.dump(result, out, allow_nan=False, separators=(",", ":"))
        out.write("\n")


if __name__ == "__main__":
    main()
