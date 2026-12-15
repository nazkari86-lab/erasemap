"""Integration check with actual torch.optim.Adam updates and a fresh signing key."""

import argparse
import json
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from erasemap.step_record import open_record, record_updates


def run(steps, version, path):
    import torch

    key = Ed25519PrivateKey.generate()
    x = torch.tensor([0.5], requires_grad=True)
    optimizer = torch.optim.Adam([x], lr=0.01, foreach=False)
    with record_updates(optimizer, key) as run:
        for _ in range(steps):
            optimizer.zero_grad()
            (x**2).sum().backward()
            optimizer.step()
    data = run.seal(version)
    receipt = open_record(data.decode(), run.pin, version)
    if int(optimizer.state[x]["step"]) != receipt["steps"] or receipt["steps"] != steps:
        raise ValueError("Adam state disagrees")
    altered = dict(receipt, steps=5 - steps)
    try:
        open_record(json.dumps(altered), run.pin, version)
    except ValueError:
        pass
    else:
        raise ValueError("Accepted changed step count")
    print("Adam", steps, "matching state, altered record refused")
    if path:
        with path.open("xb") as f:
            f.write(data)
        print("Код примера", run.pin)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--steps", type=int, choices=(2, 3))
    parser.add_argument("--copy", default="copy")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output and not args.steps:
        parser.error("--output needs --steps")
    for n in [args.steps] if args.steps else (2, 3):
        run(n, args.copy, args.output)
