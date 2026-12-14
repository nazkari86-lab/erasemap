"""Compare the normalized head to an independent direct QR refit, per deletion."""

import argparse
import json
import sys
from dataclasses import replace
from pathlib import Path

from erasemap.cohort_head import Head, fit
from erasemap.pair_archive import DELETIONS
from erasemap.pair_data import LOCK, public
from erasemap.ridge_state import gap
from scripts.verify_normalized_head import reference


def compare(left, right):
    return sum(a.index(max(a)) != b.index(max(b)) for a, b in zip(left, right, strict=True))


def assess(data, original, deleted):
    keep = tuple(row for i, block in enumerate(data.train) if i not in deleted for row in block)
    t = data.block(keep)
    h = fit(t)
    old = fit(original)
    direct = Head(*reference(keep, data.classes))
    target = h.scores(data.test)
    control = direct.scores(data.test)
    precision = max(
        gap(h.weights, direct.weights),
        gap(target, control),
        gap((h.center, h.scale), (direct.center, direct.scale)),
    )
    nextdata = data.block(keep[:32])
    trial = fit(original.combine(nextdata)).scores(data.test)
    correct = fit(t.combine(nextdata)).scores(data.test)
    changed = {}
    delta = {}
    for name, subject in [
        ("normalizer", replace(h, center=old.center, scale=old.scale)),
        ("head", replace(old, center=h.center, scale=h.scale)),
        ("archive", old),
        ("concealed", h.represent(old)),
    ]:
        other = subject.scores(data.test)
        changed[name] = compare(target, other)
        delta[name] = gap(target, other)
    changed["continued"] = compare(correct, trial)
    delta["continued"] = gap(correct, trial)
    return dict(
        deleted=[data.ids[i] for i in deleted],
        kept=len(keep),
        correct=sum(s.index(max(s)) + 1 == r[0] for s, r in zip(target, data.test, strict=True)),
        controls=len(data.test),
        qr_gap=precision,
        qr_class=compare(target, control),
        max_gap=delta,
        changed=changed,
        carried=old.center != h.center or old.scale != h.scale,
    )


def matches(current, saved):
    if type(current) is float:
        # A browser round-trip serializes integral floats such as 0.0 as integers.
        if type(saved) is int:
            return current == saved
        return type(saved) is float and abs(current - saved) <= 1e-10
    if type(current) is not type(saved):
        return False
    if isinstance(current, list):
        return len(current) == len(saved) and all(
            matches(x, y) for x, y in zip(current, saved, strict=True)
        )
    if isinstance(current, dict):
        return current.keys() == saved.keys() and all(
            matches(x, saved[k]) for k, x in current.items()
        )
    return current == saved


def run(name):
    data = public(name)
    old = data.block(tuple(row for block in data.train for row in block))
    rows = []
    for n, g in enumerate(DELETIONS, 1):
        rows.append(assess(data, old, g))
        if n % 10 == 0:
            print(name, n, flush=True)
    return dict(
        protocol=LOCK,
        dataset=name,
        cases=rows,
        max_qr=max(x["qr_gap"] for x in rows),
        errors=sum(x["qr_class"] for x in rows),
        affected={k: sum(x["changed"][k] > 0 for x in rows) for k in rows[0]["changed"]},
        good=sum(x["correct"] for x in rows),
        total=sum(x["controls"] for x in rows),
        ok=all(
            x["qr_gap"] < 1e-8 and x["qr_class"] == 0 and x["max_gap"]["concealed"] < 1e-8
            for x in rows
        ),
    )


def main():
    p = argparse.ArgumentParser()
    p.add_argument("name", choices=["mhealth", "har"])
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--check", type=Path)
    g.add_argument("--output", type=Path)
    args = p.parse_args()
    result = run(args.name)
    print({k: v for k, v in result.items() if k != "cases"})
    if args.output:
        with args.output.open("x") as f:
            f.write(
                json.dumps(result, sort_keys=True, allow_nan=False, separators=(",", ":")) + "\n"
            )
    elif not matches(result, json.loads(args.check.read_bytes())):
        sys.exit("Mismatch in normalized predictions")


if __name__ == "__main__":
    main()
