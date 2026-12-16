"""Rebuild the frozen classifier on THIS host before testing publication on its features."""

import argparse
import json
from pathlib import Path

from experiments.fixed77 import replay
from experiments.topic_transition import ROUND, trial
from scripts.verify77 import load
from scripts.verify_pulse import authenticate


def fresh(features):
    same_machine = replay(features)
    seed = authenticate(load("transition-pulse.json"), ROUND)
    output = trial(features, "linux", seed, reference=same_machine)
    output["reference"] = same_machine
    return output


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("features", type=Path)
    p.add_argument("output", type=Path)
    args = p.parse_args()
    output = fresh(args.features)
    with args.output.open("x") as out:
        json.dump(output, out, separators=(",", ":"), allow_nan=False)
        out.write("\n")
    for t in output["trials"]:
        print({k: v for k, v in t.items() if k not in {"orders", "sample"}})
