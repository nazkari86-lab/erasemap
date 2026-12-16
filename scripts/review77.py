"""Offline custody and exhaustive assessment of small weighted trials.

Only 'predict' loads the solver. Copy this single file to audit on a different machine.
"""

import argparse
import hashlib
import json
from itertools import combinations
from pathlib import Path


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def stable(value):
    return (
        json.dumps(
            value, sort_keys=True, ensure_ascii=True, allow_nan=False, separators=(",", ":")
        ).encode("ascii")
        + b"\n"
    )


def load(raw, expected):
    if digest(raw) != expected:
        raise ValueError("Digest mismatch")

    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError("Duplicate key")
        return dict(pairs)

    return json.loads(raw, object_pairs_hook=unique)


def cases(raw, expected):
    rows = load(raw, expected)
    if not isinstance(rows, list) or not rows:
        raise ValueError("Empty trial")
    names = set()
    for t in rows:
        if not isinstance(t, dict) or set(t) != {"id", "old", "clean", "costs", "k", "capacity"}:
            raise ValueError("Bad trial fields")
        tag = t["id"]
        if type(tag) is not str or not tag.strip() or tag in names:
            raise ValueError("Bad ID")
        names.add(tag)
        a, b, c = t["old"], t["clean"], t["costs"]
        if not all(type(v) is list for v in (a, b, c)) or not 1 <= len(a) == len(b) == len(c) <= 24:
            raise ValueError("Invalid row count")
        if type(a[0]) is not list or not 1 <= len(a[0]) <= 6:
            raise ValueError("Expected 1-6 positions")
        n = len(a[0])
        if any(
            type(r) is not list or len(r) != n or any(type(i) is not int for i in r) for r in a + b
        ):
            raise ValueError("Invalid matrix")
        if any(type(i) is not int or i < 1 for i in c):
            raise ValueError("Invalid price")
        if any(type(v) is not int or not 1 <= v <= n for v in (t["k"], t["capacity"])):
            raise ValueError("Invalid k or capacity")
    return rows


def predict(raw, expected):
    from erasemap.frontier import plan_frontier

    data = cases(raw, expected)
    out = []
    for t in data:
        plan = plan_frontier(**{k: v for k, v in t.items() if k != "id"}, limit=2000000)
        out.append({"id": t["id"], "plan": plan})
    return stable(dict(input=expected, plans=out))


def check_one(case, p):
    a, b, prices = case["old"], case["clean"], case["costs"]
    cap = case["capacity"]
    cols = range(len(a[0]))
    ids = set(range(len(a)))
    changed = frozenset(j for j in cols if any(x[j] != y[j] for x, y in zip(a, b, strict=True)))

    def valid(ok):
        if not ok:
            raise ValueError(f"Invalid plan for {case['id']}")

    def ids_of(row):
        valid(type(row) is list and all(type(i) is int for i in row) and len(set(row)) == len(row))
        return set(row)

    def price(group):
        return sum(prices[i] for i in group)

    def answer(row):
        return {j for _, j in sorted((-v, j) for j, v in enumerate(row))[: case["k"]]}

    valid(
        isinstance(p, dict) and p.get("status") == "OPTIMAL" and p.get("unknown") == "TARGET_ONLY"
    )
    valid(type(p.get("capacity")) is int and p["capacity"] == cap)
    direct, divert = ids_of(p.get("direct")), ids_of(p.get("divert"))
    valid(not direct & divert and direct | divert == ids)
    valid(type(p.get("cost")) is int and p["cost"] == price(divert))
    groups = p.get("groups")
    valid(type(groups) is list)
    before = [answer(x) for x in a]
    # Compute every boundary by mixing the actual score rows and sorting them anew.
    bad = {}
    for size in range(len(changed) + 1):
        for sub in combinations(sorted(changed), size):
            key = frozenset(sub)
            bad[key] = {
                i
                for i in ids
                if answer([b[i][j] if j in key else a[i][j] for j in cols]) != before[i]
            }
    fixed = bad[changed]
    valid(ids_of(p.get("mandatory")) == fixed)
    valid(type(p.get("optional_cost")) is int and p["optional_cost"] == price(divert - fixed))
    seen = frozenset()
    for group in groups:
        step = ids_of(group)
        valid(1 <= len(step) <= cap and step <= changed - seen)
        seen = seen | step
        valid(not bad[seen] & direct)
    valid(seen == changed)

    def all_orders(seen, paid):
        if seen == changed:
            yield price(paid)
            return
        for n in range(1, min(cap, len(changed - seen)) + 1):
            for more in combinations(sorted(changed - seen), n):
                new = seen.union(more)
                yield from all_orders(new, paid | bad[new])

    # No graph construction, search bound, early stop or pruning by the claimed cost.
    costs = list(all_orders(frozenset(), set()))
    optimum = min(costs)
    valid(p["cost"] == optimum)
    return {
        "id": case["id"],
        "orders": len(costs),
        "cost": optimum,
        "mandatory": price(fixed),
        "variable": optimum - price(fixed),
        "worst": max(costs),
    }


def score(raw, plans, expected, frozen):
    data = cases(raw, expected)
    answers = load(plans, frozen)
    if not isinstance(answers, dict) or answers.get("input") != expected:
        raise ValueError("Wrong input")
    entries = answers.get("plans")
    if type(entries) is not list or len(entries) != len(data):
        raise ValueError("Incomplete trial")
    records = []
    for case, item in zip(data, entries, strict=True):
        if not isinstance(item, dict) or case["id"] != item.get("id"):
            raise ValueError("Unexpected ID")
        records.append(check_one(case, item.get("plan")))
    return dict(
        status="ALL_PLANS_OPTIMAL",
        inputs=expected,
        forecasts=frozen,
        count=len(records),
        unique=len({stable({k: v for k, v in t.items() if k != "id"}) for t in data}),
        orders=sum(r["orders"] for r in records),
        choices=sum(r["worst"] > r["cost"] for r in records),
        extra_required=sum(r["variable"] > 0 for r in records),
        records=records,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    tasks = parser.add_subparsers(dest="action", required=True)
    for name in ("lock", "predict", "score"):
        task = tasks.add_parser(name)
        task.add_argument("cases", type=Path)
        if name != "lock":
            task.add_argument("plans", type=Path)
            task.add_argument("--commit", required=True)
        if name == "score":
            task.add_argument("--frozen", required=True)
    args = parser.parse_args()
    raw = args.cases.read_bytes()
    if args.action == "lock":
        cases(raw, digest(raw))
        print(digest(raw))
    elif args.action == "predict":
        predictions = predict(raw, args.commit)
        with args.plans.open("xb") as out:
            out.write(predictions)
        print(digest(predictions))
    else:
        result = score(raw, args.plans.read_bytes(), args.commit, args.frozen)
        print(json.dumps(result, indent=2))
