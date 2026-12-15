"""Check schedules against all visible states without reading the proposed graph."""

import argparse
import hashlib
import json
import math
import random
from pathlib import Path

from erasemap.publication import schedule

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "src/erasemap/publication.py"


def stable_json(x):
    return json.dumps(x, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def fingerprint(data):
    return hashlib.sha256(data).hexdigest()


def oracle(case, proposed):
    # This implementation deliberately does not use ranking, graph or SCC helpers.
    old, clean, k = case["old"], case["clean"], case["k"]
    if (
        not isinstance(old, list)
        or not isinstance(clean, list)
        or not 1 <= len(old) == len(clean) <= 12
    ):
        raise ValueError("Expected 1–12 queries")
    n = len(old[0])
    if type(k) is not int or not 1 <= k <= n <= 9:
        raise ValueError("Expected 1 <= k <= items <= 9")
    if any(
        not isinstance(r, list)
        or len(r) != n
        or any(type(x) not in (float, int) or not math.isfinite(x) for x in r)
        for r in old + clean
    ):
        raise ValueError("Invalid matrix")

    def leaders(scores):
        return frozenset(sorted(range(n), key=scores.__getitem__, reverse=True)[:k])

    base = [leaders(a) for a in old]
    eligible = [i for i, b in enumerate(clean) if leaders(b) == base[i]]
    changed = [j for j in range(n) if any(a[j] != b[j] for a, b in zip(old, clean, strict=True))]
    bits = {j: 1 << i for i, j in enumerate(changed)}
    size = 1 << len(changed)
    costs = [n + 1] * size
    costs[0] = 0
    risky = set()
    invalid = set()
    for mask in range(1, size):
        for i in eligible:
            values = [clean[i][j] if mask & bits.get(j, 0) else old[i][j] for j in range(n)]
            if leaders(values) != base[i]:
                risky.add(i)
                invalid.add(mask)
        if mask in invalid:
            continue
        # The last publication can be any nonempty subset of mask.
        last = mask
        while last:
            costs[mask] = min(costs[mask], max(costs[mask ^ last], last.bit_count()))
            last = (last - 1) & mask
    groups = proposed["groups"]
    if (
        proposed["included"] != eligible
        or proposed["excluded"] != [q for q in range(len(old)) if q not in eligible]
        or proposed["vulnerable"] != sorted(risky)
        or any(not g for g in groups)
        or sorted(j for group in groups for j in group) != changed
    ):
        raise ValueError("Invalid coverage or action list")
    current = 0
    for group in groups:
        current += sum(bits[j] for j in group)
        if current in invalid:
            raise ValueError("Unsafe intermediate set")
    if current != size - 1 or max(map(len, groups), default=0) != costs[-1]:
        raise ValueError("Incomplete or nonminimal atomic width")
    return dict(states=size, eligible=len(eligible), vulnerable=len(risky), required=costs[-1])


def examples():
    rng = random.Random(20261216)
    for i in range(160):
        n = rng.randint(3, 7)
        a = [[rng.randrange(6) for _ in range(n)] for _ in range(4)]
        b = [[rng.randrange(6) for _ in range(n)] for _ in range(4)]
        k = rng.randrange(1, n)
        if i % 4 == 1:
            b = [[x - 3 for x in row] for row in a]
        elif i % 4 == 2:
            a[0][:2], a[1][:2] = [8, 6], [6, 8]
            b[0][:2], b[1][:2] = [4, 2], [2, 4]
            for row in (a[0], a[1], b[0], b[1]):
                row[2:] = [-1] * (n - 2)
            k = 1
        elif i % 4 == 3:
            b = [r[:] for r in a]
            b[0][0] += 1
        yield dict(id=str(i), old=a, clean=b, k=k)


def check(cases):
    if not isinstance(cases, list) or not cases:
        raise ValueError("No cases")
    ids = set()
    records = []
    for c in cases:
        if (
            set(c) != {"id", "old", "clean", "k"}
            or not isinstance(c["id"], str)
            or not c["id"]
            or c["id"] in ids
        ):
            raise ValueError("Missing or duplicate case ID or unexpected field")
        ids.add(c["id"])
        proposed = schedule(c["old"], c["clean"], c["k"])
        result = oracle(c, proposed)
        records.append(dict(id=c["id"], **result, groups=proposed["groups"]))
    return dict(
        cases=len(records),
        states=sum(v["states"] for v in records),
        multi=sum(v["required"] > 1 for v in records),
        eligible=sum(v["eligible"] for v in records),
        vulnerable=sum(v["vulnerable"] for v in records),
        inputs=fingerprint(stable_json(cases)),
        results=fingerprint(stable_json(records)),
    )


def unique(items):
    obj = dict(items)
    if len(items) != len(obj):
        raise ValueError("Duplicate key")
    return obj


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--cases", type=Path)
    p.add_argument("--pin", help="Previously saved SHA-256 of publication.py")
    p.add_argument("--check", action="store_true")
    args = p.parse_args()
    pin = fingerprint(SOURCE.read_bytes())
    if args.cases and (args.pin != pin or args.check):
        p.error("Provide the frozen --pin. --check is only for the included cases.")
    data = (
        json.loads(args.cases.read_bytes(), object_pairs_hook=unique)
        if args.cases
        else list(examples())
    )
    result = dict(source=pin, scope="provided" if args.cases else "internal", **check(data))
    if (
        args.check
        and json.loads((ROOT / "benchmark/results/enumeration.json").read_bytes()) != result
    ):
        raise SystemExit("Stored enumeration does not match this version")
    print(json.dumps(result, indent=2))
