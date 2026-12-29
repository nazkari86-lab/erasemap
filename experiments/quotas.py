"""Prospective 144-case trial, write-once plans before either solver."""

import argparse
import hashlib
import json
from pathlib import Path

from erasemap.rollback import plan
from scripts.verify_pulse import authenticate

D = Path(__file__).resolve().parents[1] / "benchmark/quotas"
ROUND = 6771384
MODEL = "57cee3ac3acb21e456f45a5b45f5d3e895a308be7582297d45e12501124887de"


def case(salt, g, i):
    def field(k):
        raw = f"quotas/{salt}/{g}/{i}/{k}".encode("ascii")
        return int.from_bytes(hashlib.sha256(raw).digest(), "big")

    n = 4 + field(0) % 4
    hist = [1 + field(10 + t) % 13 for t in range(n)]
    slots = [field(20 + j) % 5 for j in range(4)]
    if g == 0:
        slots = [1 + field(1) % 3] * 3
    if g == 1:
        slots = [9, 1, 1]
    if g == 3:
        slots = [0, 1, 2, 3]
        hist[1::2] = [0] * (n // 2)
    if g == 4:
        slots = slots[:3]
        hist[field(2) % n] *= 10**24
    failures = [1, 1, 2, field(1) % 4, field(1) % 3, i % 5][g]
    return dict(group=g, index=i, histogram=hist, slots=slots, failures=failures)


def candidates(salt):
    for g in range(6):
        for i in range(24):
            row = case(salt, g, i)
            decision = plan(row["histogram"], row["slots"], row["failures"])
            yield dict(**row, **decision)


def reproduce():
    code = D.parents[1] / "src/erasemap/rollback.py"
    if hashlib.sha256(code.read_bytes()).hexdigest() != MODEL:
        raise ValueError("Changed algorithm")
    salt = authenticate(json.loads((D / "beacon.json").read_bytes()), ROUND)
    rows = list(candidates(salt))
    return (
        "[\n" + ",\n".join(json.dumps(r, separators=(",", ":")) for r in rows) + "\n]\n"
    ).encode()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--write", action="store_true")
    dest = D / "plans.json"
    data = reproduce()
    if p.parse_args().write:
        with dest.open("xb") as out:
            out.write(data)
    if dest.read_bytes() != data:
        raise ValueError("Predictions changed")
    print("plans", hashlib.sha256(data).hexdigest())
