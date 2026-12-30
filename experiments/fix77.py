"""Four-thread counterfactual. Change only initial storage in a fresh CSV fit.

The original Parquet replay was archived before the layout hypothesis was proposed.
It is never used to initialize the model, train, select examples, or choose hyperparameters.
"""

import argparse
import json
from pathlib import Path

import torch

from experiments.random77 import D, check, run
from scripts.audit_random77 import design

if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument("seed", type=int)
    args.add_argument("mode", choices=["topics", "early"])
    args.add_argument("out", type=Path)
    a = args.parse_args()
    torch.set_num_threads(4)
    torch.use_deterministic_algorithms(True)
    result = run(a.seed, a.mode, "refit", Path.home() / ".cache/erasemap/polyai")
    c = design(a.seed, a.mode)[0]
    for k, v in c.items():
        if k not in ("draw_code", "code"):
            check(result["common"][k] == v, "Unexpected inputs: " + k)
    result["layout_test"] = dict(
        cpu=next(
            x.split(":", 1)[1].strip()
            for x in Path("/proc/cpuinfo").read_text().splitlines()
            if x.startswith("model name")
        )
        if Path("/proc/cpuinfo").exists()
        else "local",
        threads=torch.get_num_threads(),
        alignment=64,
    )
    with a.out.open("x") as f:
        json.dump(result, f, allow_nan=False, separators=(",", ":"))
    historic = D / f"random-{a.mode}-{a.seed}"
    saved = json.loads((historic / "repair.json").read_bytes())
    for key in ("environment", "checkpoint", "coverage", "now", "next"):
        check(result[key] == saved[key], "Does not reproduce archived replay: " + key)
    print("Fresh aligned fit matches archived replay including optimizer, logits and continuation.")
