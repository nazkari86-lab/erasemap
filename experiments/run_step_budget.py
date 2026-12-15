"""Replay selective journal access. Mode labels are revealed only to the scorer."""

import argparse
import gzip
import json
import random
from collections import Counter
from hashlib import sha256
from pathlib import Path

from erasemap.rank_audit import rank
from erasemap.rank_replay import OWNERS, rows_for, validate
from experiments.run_rank import ROOT

PLAN = "cd6fee316f956d5763b74b7e2801783cbf39f1fd39e9019275ac9a7585e39b4e"
DATA = "547ffadf6a24dec10aa2f1d25aaa45ad832594cd02c06bbe9b40aaf7fda9e6fb"


def generate(path):
    raw = gzip.decompress(path.read_bytes())
    if sha256((ROOT / "step-budget-v1.txt").read_bytes()).hexdigest() != PLAN:
        raise ValueError("Protocol changed")
    if sha256(raw).hexdigest() != DATA:
        raise ValueError("Data changed")
    obj = json.loads(raw)
    if obj["protocol"] != PLAN or obj["torch"] != "2.12.0":
        raise ValueError("Study mismatch")
    expected = [
        (name, seed, unit, rep)
        for name, units in OWNERS.items()
        for seed in (2521, 2531, 2539)
        for unit in units
        for rep in range(2)
    ]
    for t, label in zip(obj["rows"], expected, strict=True):
        if (t["name"], t["seed"], t["owner"], t["rep"]) != label:
            raise ValueError("Incomplete study")
        validate(t, modes=True)
        rows = rows_for(t, "agree")
        for start, fault, mode in [(20, 0, 0), (40, 1, 0), (60, 0, 1), (100, 1, 1)]:
            for y in rows[start : start + 20]:
                ranks = tuple(rank(g, y, 1).worst for g in (rows[:20], rows[80:100]))
                yield ranks, (label[0], fault, mode)


def order(visible):
    # Both denominators equal 21 so only numerator 1 triggers a signal.
    diff = [i for i, (a, b) in enumerate(visible) if (a == 1) != (b == 1)]
    return dict(
        random=list(range(len(visible))),
        split=diff,
        sorted=sorted(diff, key=lambda i: max(visible[i])),
    )


def score(events, asked, drop=False):
    missing = set(asked[4::5]) if drop else set()
    requested = set(asked)
    by = {"all": Counter(clean=0, fault=0, ambiguous=0, requested=0, missing=0)}
    for i, ((a, b), (name, fault, mode)) in enumerate(events):
        available = i in requested and i not in missing
        decision = (a, b)[mode] == 1 if available else max(a, b) == 1
        if decision and (a, b)[mode] != 1:
            raise AssertionError("Added an impossible signal")
        for group in ("all", f"{name}_{2 + mode}"):
            totals = by.setdefault(group, Counter())
            totals["fault_n" if fault else "clean_n"] += 1
            totals["fault" if fault else "clean"] += int(decision)
            totals["ambiguous"] += int((a == 1) != (b == 1) and not available)
            totals["requested"] += int(i in requested)
            totals["missing"] += int(i in missing)
    return by


def replay(path):
    events = list(generate(path))
    if len(events) != 10560:
        raise ValueError("Count mismatch")
    random.Random(3127).shuffle(events)
    policies = order([pair for pair, _ in events])
    none = score(events, [])
    frontier = {}
    for pct in (1, 2, 5, 10, 100):
        limit = len(events) * pct // 100
        row = {name: score(events, ids[:limit]) for name, ids in policies.items()}
        row["lost"] = score(events, policies["sorted"][:limit], True)
        if row["sorted"]["all"]["ambiguous"] != max(0, len(policies["split"]) - limit):
            raise AssertionError("Nonminimal ambiguity")
        frontier[str(pct)] = row
    for k, values in frontier["100"]["random"].items():
        for field in ("fault", "clean", "ambiguous"):
            if values[field] != frontier["100"]["sorted"][k][field]:
                raise AssertionError("Selective and full disagree")
    a = frontier["5"]["sorted"]["all"]
    b = frontier["5"]["split"]["all"]
    return dict(
        protocol=PLAN,
        data=DATA,
        none=none,
        frontier=frontier,
        primary=a["fault"] > b["fault"] and a["clean"] == none["all"]["clean"],
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, default=ROOT / "step-budget-v1.json.gz")
    out = parser.add_mutually_exclusive_group(required=True)
    out.add_argument("--check", type=Path)
    out.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = replay(args.data)
    raw = json.dumps(result, sort_keys=True, indent=2) + "\n"
    if args.check:
        if args.check.read_text(encoding="utf-8") != raw:
            raise ValueError("Changed result")
    else:
        with args.output.open("x", encoding="utf-8") as f:
            f.write(raw)
    print("No journal", dict(result["none"]["all"]))
    for pct in ("5", "100"):
        for method, v in result["frontier"][pct].items():
            print(pct, method, dict(v["all"]))
    print("Primary", result["primary"])


if __name__ == "__main__":
    main()
