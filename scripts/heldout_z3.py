"""Independent integer challenge generator and SMT schedule auditor."""
import hashlib
import json
import random
import re
import subprocess
import sys
from collections import Counter


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def hex64(value):
    return type(value) is str and re.fullmatch(r"[0-9a-fA-F]{64}", value) is not None


def generate(seed):
    require(hex64(seed), "seed must be 64 hex digits")
    rng = random.Random(int(seed, 16))
    cases = []
    for index in range(200):
        family = index % 5
        n = rng.randint(3 if family >= 2 else 2, 7)
        k = 1 if family == 4 else rng.randint(1, n - 1)
        positions = list(range(n))
        rng.shuffle(positions)
        winners = positions[:k]
        outsiders = positions[k:]
        a, b = winners[0], outsiders[0]
        old, clean = [], []

        def add(before, after):
            old.append(before)
            clean.append(after)

        def base():
            row = [rng.randint(-8, -4) for _ in range(n)]
            for p in winners:
                row[p] = rng.randint(10, 14)
            return row

        def crossing(up):
            x, y = base(), base()
            # Both endpoints retain the winner. Other columns stay away.
            for p in range(n):
                if p not in (a, b):
                    y[p] = x[p]
            lo = rng.randint(-2, 2)
            gap = rng.randint(1, 3)
            x[a], x[b] = lo + 2 * gap, lo + gap
            y[a], y[b] = lo, lo - gap
            if up:
                x, y = y, x
            add(x, y)

        crossing(False)
        if family in (1, 3):
            crossing(True)
        if family == 2:
            # Several outsiders share the moving boundary.
            x, y = old[0][:], clean[0][:]
            for p in outsiders[1:]:
                x[p], y[p] = x[b], y[b]
            add(x, y)
        if family == 3:
            # Exact ties at the boundary, with ID deciding membership.
            x = base()
            for p in range(n):
                if p not in (a, b):
                    x[p] = 20 if p in winners else -20
            x[a] = x[b] = 0
            y = x[:]
            y[a] = y[b] = 3
            add(x, y)
        if family == 4:
            # Three pairwise precedence requirements form a cycle.
            c = next(p for p in positions if p not in (a, b))
            for winner, loser in ((b, c), (c, a)):
                x = [rng.randint(-12, -9) for _ in range(n)]
                y = x[:]
                x[winner], x[loser] = 8, 6
                y[winner], y[loser] = 4, 2
                add(x, y)
        # Stable control, including exact ties within the selected set.
        x = base()
        for p in winners:
            x[p] = 12
        add(x, x[:])
        # Excluded query changes membership at the endpoints.
        x, y = base(), base()
        for p in range(n):
            y[p] = x[p]
        x[a], x[b] = 15, -2
        y[a], y[b] = -2, 15
        add(x, y)
        if family in (0, 2, 4):
            x = base()
            y = [v + rng.randint(-2, 2) for v in x]
            add(x, y)
        order = list(range(len(old)))
        rng.shuffle(order)
        ident = digest(bytes.fromhex(seed) + index.to_bytes(4, "big"))[:24]
        cases.append({"id": ident, "old": [old[i] for i in order],
                      "clean": [clean[i] for i in order], "k": k})
    return cases


def top(row, k):
    return set(sorted(range(len(row)), key=lambda p: (-row[p], p))[:k])


def beats(x, p, y, q):
    return x > y or (x == y and p < q)


def classify(case):
    require(type(case) is dict and set(case) == {"id", "old", "clean", "k"},
            "invalid case fields")
    require(type(case["id"]) is str and bool(case["id"]), "invalid id")
    old, clean, k = case["old"], case["clean"], case["k"]
    require(type(old) is list and type(clean) is list and
            1 <= len(old) == len(clean) <= 12, "invalid query count")
    require(type(old[0]) is list and 1 <= len(old[0]) <= 9, "invalid width")
    n = len(old[0])
    require(type(k) is int and 1 <= k <= n, "invalid k")
    for row in old + clean:
        require(type(row) is list and len(row) == n and
                all(type(v) is int for v in row), "invalid integer matrix")
    included, excluded, vulnerable = [], [], []
    for i, (x, y) in enumerate(zip(old, clean)):
        winners = top(x, k)
        if winners != top(y, k):
            excluded.append(i)
            continue
        included.append(i)
        # Independent column choices suffice to witness a changed top-k set.
        if any(beats(vq, q, vp, p)
               for p in winners for q in range(n) if q not in winners
               for vp in (x[p], y[p]) for vq in (x[q], y[q])):
            vulnerable.append(i)
    changed = [p for p in range(n) if any(x[p] != y[p] for x, y in zip(old, clean))]
    return n, included, excluded, vulnerable, changed


def validate_plan(case, result):
    n, inc, exc, vuln, changed = classify(case)
    require(type(result) is dict and
            set(result) == {"id", "groups", "included", "excluded", "vulnerable"},
            "invalid result fields")
    require(result["id"] == case["id"], "id mismatch")
    for key, expected in (("included", inc), ("excluded", exc), ("vulnerable", vuln)):
        actual = result[key]
        require(type(actual) is list and all(type(v) is int for v in actual)
                and actual == expected, "incorrect " + key)
    groups = result["groups"]
    require(type(groups) is list and all(type(g) is list and len(g) > 0 and
            all(type(p) is int and 0 <= p < n for p in g) for g in groups),
            "invalid groups")
    require(sorted(p for g in groups for p in g) == changed,
            "groups must partition changed positions")
    rows = [r[:] for r in case["old"]]
    targets = {i: top(rows[i], case["k"]) for i in inc}
    for group in groups:
        for i, row in enumerate(rows):
            for p in group:
                row[p] = case["clean"][i][p]
        require(all(top(rows[i], case["k"]) == targets[i] for i in inc),
                "unsafe group boundary")
    require(rows == case["clean"], "incomplete final state")
    return max(map(len, groups), default=0), inc, exc, vuln, changed


def numeral(v):
    return str(v) if v >= 0 else "(- %d)" % -v


def smaller_schedule(case, inc, changed, width):
    """Return SAT for a schedule of width at most width-1, UNSAT otherwise."""
    if width == 0:
        require(not changed, "zero width with changes")
        return "unsat"
    n = len(case["old"][0])
    m = len(changed)
    lines = ["(set-logic QF_LIA)"]
    for p in changed:
        lines += [f"(declare-const t{p} Int)", f"(assert (and (<= 1 t{p}) (<= t{p} {m})))"]
    for t in range(1, m + 1):
        terms = " ".join(f"(ite (= t{p} {t}) 1 0)" for p in changed)
        lines.append(f"(assert (<= (+ 0 {terms}) {width - 1}))")
    for i in inc:
        x, y = case["old"][i], case["clean"][i]
        winners = top(x, case["k"])

        def visible(p, t):
            if x[p] == y[p]:
                return numeral(x[p])
            return f"(ite (<= t{p} {t}) {numeral(y[p])} {numeral(x[p])})"

        for t in range(1, m + 1):
            for p in sorted(winners):
                for q in range(n):
                    if q not in winners:
                        op = ">=" if p < q else ">"
                        lines.append(f"(assert ({op} {visible(p,t)} {visible(q,t)}))")
    lines.append("(check-sat)")
    proc = subprocess.run(["z3", "-in"], input="\n".join(lines) + "\n",
                          text=True, capture_output=True, timeout=20, check=False)
    answer = proc.stdout.strip()
    require(proc.returncode == 0 and not proc.stderr.strip() and answer in ("sat", "unsat"),
            "solver failure: " + (answer + " " + proc.stderr).strip())
    return answer


def audit(cases, predictions):
    require(type(cases) is list and bool(cases), "empty or invalid cases")
    require(type(predictions) is dict and set(predictions) == {"commit", "results"}
            and hex64(predictions["commit"]), "invalid predictions envelope")
    results = predictions["results"]
    require(type(results) is list and len(results) == len(cases), "result count mismatch")
    ids = set()
    records = []
    widths = Counter()
    counts = Counter()
    for case, result in zip(cases, results):
        width, inc, exc, vuln, changed = validate_plan(case, result)
        require(case["id"] not in ids, "duplicate case id")
        ids.add(case["id"])
        answer = smaller_schedule(case, inc, changed, width)
        require(answer == "unsat", "nonminimal width for " + case["id"])
        widths[width] += 1
        counts.update(included=len(inc), excluded=len(exc), vulnerable=len(vuln),
                      controls=len(inc) - len(vuln), changed=len(changed))
        records.append({"id": case["id"], "width": width, "smaller": answer,
                        "changed": changed})
    require(counts["vulnerable"] > 0, "no vulnerable queries")
    return {"verdict": "PASS", "cases": len(cases), "counts": dict(counts),
            "widths": dict(sorted(widths.items())), "records": records}


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "duplicate JSON key")
        result[key] = value
    return result


def read_json(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle, object_pairs_hook=unique_object,
                         parse_constant=lambda _: require(False, "nonfinite JSON"))


def main(args):
    if len(args) == 2 and args[0] == "make":
        print(json.dumps(generate(args[1]), separators=(",", ":")))
    elif len(args) == 3 and args[0] == "audit":
        report = audit(read_json(args[1]), read_json(args[2]))
        print(json.dumps(report, separators=(",", ":")))
    else:
        raise ValueError("usage: make SEEDhex64 | audit cases.json predictions.json")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        print(json.dumps({"verdict": "FAIL", "error": str(exc)}))
        sys.exit(1)
