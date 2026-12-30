"""Frozen trial. The reference algorithms are separate from prediction."""

import argparse
import hashlib
import json
from pathlib import Path

from erasemap import domains
from scripts.verify_pulse import authenticate

ROUND = 6774098
D = Path(__file__).resolve().parents[1] / "benchmark/domains"


def generate(seed):
    for group in range(6):
        for i in range(32):

            def draw(k, g=group, j=i):
                key = f"domain-v1/{seed}/{g}/{j}/{k}"
                return int.from_bytes(hashlib.sha256(key.encode("ascii")).digest(), "big")

            n = 3 + draw(0) % 2 if group < 4 else 6 + draw(0) % 3
            hist = [1 + draw(10 + t) % 19 for t in range(n)]
            sizes, limits, fault = [
                ([2, 2], [1, 0], 1),
                ([2, 2, 1], [1, 1, 0], 1),
                ([2, 2, 2], [1, 1, 1], 1),
                ([2, 1, 2], [i % 3, 0, 1], i % 4),
                ([3, 2, 2], [1, 1, 1], 1),
                ([2, 3, 2], [0, 1, 1], 2),
            ][group]
            slots = [
                [
                    int(group != 3) + draw(100 + z * 10 + h) % (2 if group < 4 else 3)
                    for h in range(size)
                ]
                for z, size in enumerate(sizes)
            ]
            if group in (1, 5):
                hist[1 + draw(60) % (n - 1)] *= 20
            if group == 3:
                hist[draw(61) % n] = 0
            yield dict(histogram=hist, zones=slots, host_failures=limits, zone_failures=fault)


def predictions(seed):
    return [{"case": case, "plan": domains.plan(**case)} for case in generate(seed)]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--freeze", action="store_true")
    args = parser.parse_args()
    seed = authenticate(json.loads((D / "beacon.json").read_bytes()), ROUND)
    raw = (json.dumps(predictions(seed), sort_keys=True, separators=(",", ":")) + "\n").encode()
    if args.freeze:
        with (D / "plans.json").open("xb") as out:
            out.write(raw)
    if (D / "plans.json").read_bytes() != raw:
        raise ValueError("Plans changed")
    print(ROUND, hashlib.sha256(raw).hexdigest())


if __name__ == "__main__":
    main()
