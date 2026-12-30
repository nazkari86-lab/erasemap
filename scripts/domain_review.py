"""Offline reviewer for private cases. Never import the candidate or run a submitted program."""

import argparse
import json
import math
import secrets
import sys
from hashlib import sha256
from pathlib import Path

if __package__:
    from scripts.domain_oracle import evaluate, optimum
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from domain_oracle import evaluate, optimum


def unique(pairs):
    result = {}
    for k, v in pairs:
        if k in result:
            raise ValueError("Duplicate JSON key")
        result[k] = v
    return result


def read(path):
    raw = path.read_bytes()
    if len(raw) > 4000000:
        raise ValueError("Input too large")
    return json.loads(raw, object_pairs_hook=unique), sha256(raw).hexdigest()


def fresh():
    cases = []
    for i in range(120):
        zones = [[secrets.randbelow(3) for _ in range(n)] for n in ([2, 2, 1] if i % 2 else [2, 2])]
        if i % 4 != 3:
            zones = [[max(1, b) for b in row] for row in zones]
        cases.append(
            dict(
                histogram=[1 + secrets.randbelow(500) for _ in range(4 + i % 2)],
                zones=zones,
                host_failures=[secrets.randbelow(len(z)) for z in zones],
                zone_failures=i % 3 if len(zones) == 3 else i // 2 % 2,
            )
        )
    return cases


def check_cases(cases):
    keys = {"zones", "zone_failures", "host_failures", "histogram"}
    if (
        not isinstance(cases, list)
        or not 1 <= len(cases) <= 500
        or any(not isinstance(c, dict) or set(c) != keys for c in cases)
    ):
        raise ValueError("Provide a nonempty list of cases")
    seen = set()
    for c in cases:
        key = json.dumps(c, sort_keys=True)
        if key in seen:
            raise ValueError("Duplicate case")
        seen.add(key)
        n = len(c["histogram"]) - 1
        q = [h for zone in c["zones"] for h in zone]
        if (
            n > 7
            or len(q) > 6
            or any(type(b) is not int or b < 0 for b in q)
            or math.prod(math.comb(n, min(n, b)) for b in q) > 8000
        ):
            raise ValueError("Case exceeds the exhaustive review budget")
        evaluate(c, [[[] for _ in z] for z in c["zones"]])


def score(cases, reply, case_hash):
    check_cases(cases)
    if (
        not isinstance(reply, dict)
        or set(reply) != {"cases_sha256", "plans"}
        or reply["cases_sha256"] != case_hash
        or not isinstance(reply["plans"], list)
        or len(cases) != len(reply["plans"])
    ):
        raise ValueError("Missing plans or changed cases")
    wrong = []
    positive = 0
    for i, (c, p) in enumerate(zip(cases, reply["plans"], strict=True)):
        if not isinstance(p, dict) or type(p.get("saved")) is not int:
            raise ValueError("Invalid answer")
        actual = evaluate(c, p["servers"])
        target = optimum(c)
        positive += int(target > 0)
        if p["saved"] != actual or actual != target:
            wrong.append(dict(index=i, claimed=p["saved"], achieved=actual, optimum=target))
    return dict(
        cases=len(cases),
        positive_optima=positive,
        mismatches=wrong,
        cases_sha256=case_hash,
        all_equal=not wrong,
    )


def save(path, obj):
    with path.open("x", encoding="utf-8") as f:
        print(json.dumps(obj, separators=(",", ":")), file=f)
    print(sha256(path.read_bytes()).hexdigest(), path)


def main():
    command = argparse.ArgumentParser()
    sub = command.add_subparsers(dest="action", required=True)
    for name in ("new", "seal", "score"):
        p = sub.add_parser(name)
        p.add_argument("cases", type=Path)
        if name == "score":
            p.add_argument("reply", type=Path)
            p.add_argument("report", type=Path)
    args = command.parse_args()
    if args.action == "new":
        data = fresh()
        check_cases(data)
        save(args.cases, data)
        return 0
    data, digest = read(args.cases)
    if args.action == "seal":
        check_cases(data)
        print(digest)
        return 0
    response, hash_reply = read(args.reply)
    result = score(data, response, digest)
    save(args.report, dict(**result, reply_sha256=hash_reply))
    return 0 if result["all_equal"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
