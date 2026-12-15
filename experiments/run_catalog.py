"""Deterministic SQLite and mixed-index replay. No external services."""

import argparse
import json
import random
from collections import Counter
from hashlib import sha256
from itertools import product
from pathlib import Path

from erasemap.basket import load
from erasemap.catalog import minimum, top, trial, witness
from scripts.verify_mixed_oracle import minimum as brute


def oracle():
    def verify(x, y, k):
        expect = brute(x, y, k)
        if minimum(x, y, k) != expect:
            raise ValueError((x, y, k))
        for i, c in enumerate(expect):
            z = witness(x, y, k, i)
            if c is None:
                if z is not None:
                    raise ValueError("Impossible")
                continue
            values = tuple(y[j] if j in z else v for j, v in enumerate(x))
            if len(set(z)) != c or i not in top(values, k):
                raise ValueError("Bad witness")

    total = 0
    for n in range(1, 5):
        for seq in product((-1, 0, 1), repeat=2 * n):
            for k in range(1, n + 1):
                verify(seq[:n], seq[n:], k)
                total += 1
    rng = random.Random(441)
    for n in range(5, 11):
        for _ in range(60):
            q = tuple(rng.randrange(-4, 5) for _ in range(2 * n))
            verify(q[:n], q[n:], rng.randint(1, n))
            total += 1
    return total


def study():
    out = dict(oracle=oracle(), results={})
    for source in ("retail", "click"):
        rows = [trial(source, o).report for o in load(source).examples()]
        cases = [c for r in rows for c in r["cases"]]
        found = [c for c in cases if c["extra"]]
        summary = dict(
            owners=len(rows),
            contexts=len(cases),
            changes=sum(r["changed"] for r in rows),
            unchanged=sum(not r["changed"] for r in rows),
            differ=sum(c["clean"] != c["old"] for c in cases),
            members=sum(c["union"] > 5 for c in cases),
            missed=len(found),
            possible_extra=sum(c["extra"] for c in found),
            affected=[r["owner"] for r in rows if r["case"]["extra"]],
            smallest=dict(Counter(str(len(c["stale"])) for c in found)),
        )
        print(source, summary, flush=True)
        out["results"][source] = dict(summary=summary, rows=rows)
    return out


def verify_portable(observed, saved):
    """Check every index result and bind the local and archived float state separately."""
    data = Path("benchmark/results/row-cost-v1.json").read_bytes()
    if (
        sha256(data).hexdigest()
        != "9d2a5bac31ecf2c212b6c90cdcfeb9d625623cc99b9ef25b74aa39474df1fc41"
    ):
        raise ValueError("Changed original training evidence")
    truth = json.loads(data)["results"]
    differences = 0
    # trial() already compares the full state to a clean SQL refit on this platform.
    for source in ("click", "retail"):
        index = {row["owner"]: row["state"] for row in truth[source]["rows"]}
        ref = saved["results"][source]["rows"]
        for a, b in zip(observed["results"][source]["rows"], ref, strict=True):
            if b["model"] != index[b["owner"]]:
                raise ValueError("Incorrect saved model fingerprint")
            if a["model"] != b["model"]:
                differences += 1

    def portable_view(doc):
        from copy import deepcopy

        view = deepcopy(doc)
        for result in view["results"].values():
            for row in result["rows"]:
                del row["model"]
        return json.dumps(view, allow_nan=False, sort_keys=True)

    if portable_view(observed) != portable_view(saved):
        raise ValueError("Catalogue, recovery or ranking changed")
    print("Cross-platform floating-point state hash differences:", differences)
    print("Every local replay matched a local refit. All four index hashes and rankings matched.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    g = parser.add_mutually_exclusive_group(required=True)
    g.add_argument("--output", type=Path)
    g.add_argument("--check", type=Path)
    g.add_argument("--check-portable", type=Path)
    args = parser.parse_args()
    payload = json.dumps(study(), sort_keys=True, allow_nan=False) + "\n"
    if args.check_portable:
        verify_portable(json.loads(payload), json.loads(args.check_portable.read_bytes()))
    elif args.check:
        if payload != args.check.read_text():
            raise ValueError("Catalogue replay changed")
    else:
        args.output.write_text(payload)


if __name__ == "__main__":
    main()
