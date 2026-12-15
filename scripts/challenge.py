"""Fresh, reproducible INTERNAL trials for CI. No case filtering or retries by outcome."""

import argparse
import json
import random
import secrets
from pathlib import Path


def generate(seed):
    rng = random.Random(seed)
    cases = []
    for family in ("mixed", "ties", "conflicts", "controls", "oblique"):
        for number in range(32):
            n = rng.randint(3, 8)
            k = rng.randint(1, n - 1)
            old, clean = [], []
            if family == "conflicts":
                k = 1
                permutation = rng.sample(range(n), n)
                for a, b in zip(permutation, permutation[1:] + permutation[:1], strict=True):
                    row = [-100] * n
                    row[a], row[b] = 10, 6
                    after = row.copy()
                    after[a], after[b] = 4, 3
                    old.append(row)
                    clean.append(after)
            else:
                for _ in range(rng.randint(3, 9)):
                    size = 2 if family == "ties" else 100
                    before = [rng.randint(-size, size) for _ in range(n)]
                    if family == "controls":
                        after = [x + 0.25 for x in before]
                    elif family == "oblique":
                        after = [x - rng.randint(0, 120) for x in before]
                    else:
                        after = [rng.randint(-size, size) for _ in range(n)]
                    old.append(before)
                    clean.append(after)
            cases.append(dict(id=f"{family}-{number}", old=old, clean=clean, k=k))
    rng.shuffle(cases)
    return cases


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("directory", type=Path)
    cli.add_argument("--seed", type=int, default=None)
    args = cli.parse_args()
    seed = secrets.randbits(128) if args.seed is None else args.seed
    args.directory.mkdir(exist_ok=False)
    (args.directory / "seed.txt").write_text(str(seed) + "\n")
    (args.directory / "cases.json").write_text(json.dumps(generate(seed)) + "\n")
    print("Internal replication seed", seed)
