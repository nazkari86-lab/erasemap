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


MAX_BYTES = 4_000_000
PROTOCOL = "erasemap-domain-review-v2"
ARCHIVE_SHA256 = "60e53282c83728afdf75f4bc008371d4ea6427b40bad80465ed57d0267ea0146"


def unique(pairs):
    result = {}
    for k, v in pairs:
        if k in result:
            raise ValueError("Duplicate JSON key")
        result[k] = v
    return result


def reject_number(value):
    raise ValueError(f"Expected integer JSON values, got {value[:32]}")


def read(path, expected=None):
    with path.open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError(f"Input too large: {path}")
    digest = sha256(raw).hexdigest()
    if expected is not None and digest != expected:
        raise ValueError(f"SHA-256 mismatch: {path}")
    data = json.loads(
        raw, object_pairs_hook=unique, parse_constant=reject_number, parse_float=reject_number
    )
    return data, digest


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
        zones = c["zones"]
        if (
            not isinstance(c["histogram"], list)
            or not c["histogram"]
            or not isinstance(zones, list)
            or not zones
            or any(not isinstance(zone, list) or not zone for zone in zones)
        ):
            raise ValueError("Expected a histogram and nonempty zones of host quotas")
        n = len(c["histogram"]) - 1
        q = [h for zone in c["zones"] for h in zone]
        if (
            n > 7
            or len(q) > 6
            or any(type(b) is not int or b < 0 for b in q)
            or math.prod(math.comb(n, min(n, b)) for b in q) > 8000
        ):
            raise ValueError("Case exceeds the exhaustive review budget")
        evaluate(c, [[[] for _ in z] for z in zones])
        key = json.dumps(c, sort_keys=True)
        if key in seen:
            raise ValueError("Duplicate case")
        seen.add(key)


def capacity(slots, failures):
    """Find the largest number of points with enough distinct replica slots."""
    copies = failures + 1
    if copies > len(slots):
        return 0
    lo, hi = 0, sum(slots) // copies
    while lo < hi:
        middle = (lo + hi + 1) // 2
        if sum(min(s, middle) for s in slots) >= copies * middle:
            lo = middle
        else:
            hi = middle - 1
    return lo


def check_claims(case, plan, achieved):
    """Check any extra claims without using them to calculate the optimum."""
    fields = {"servers", "saved", "weight", "replay", "points", "capacity", "zone_capacity"}
    if set(plan) - fields:
        raise ValueError("Unexpected plan fields")
    weight = sum(case["histogram"])
    expected = {"weight": weight, "replay": len(case["histogram"]) * weight - achieved}
    if "capacity" in plan or "zone_capacity" in plan:
        local = [
            capacity(zone, failures)
            for zone, failures in zip(case["zones"], case["host_failures"], strict=True)
        ]
        expected.update(zone_capacity=local, capacity=capacity(local, case["zone_failures"]))
    if "points" in plan:
        # Each advertised checkpoint must survive every permitted combination of outages.
        protected = []
        for step in range(1, len(case["histogram"])):
            live = sum(
                sum(step in host for host in hosts) > failures
                for hosts, failures in zip(plan["servers"], case["host_failures"], strict=True)
            )
            if live > case["zone_failures"]:
                protected.append(step)
        expected["points"] = protected
    # JSON distinguishes booleans and integers even when Python considers them equal.
    return [
        name
        for name, value in expected.items()
        if name in plan and json.dumps(plan[name]) != json.dumps(value)
    ]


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
    records = []
    wrong = []
    for i, (c, p) in enumerate(zip(cases, reply["plans"], strict=True)):
        if not isinstance(p, dict) or type(p.get("saved")) is not int or "servers" not in p:
            raise ValueError(f"Invalid answer at index {i}")
        try:
            actual = evaluate(c, p["servers"])
            errors = check_claims(c, p, actual)
        except ValueError as exc:
            raise ValueError(f"Plan {i}: {exc}") from exc
        target = optimum(c)
        if p["saved"] != actual:
            errors.append("saved")
        if actual != target:
            errors.append("suboptimal")
        row = dict(index=i, claimed=p["saved"], achieved=actual, optimum=target, errors=errors)
        records.append(row)
        if errors:
            wrong.append(row)
    positive = sum(r["optimum"] > 0 for r in records)
    verdict = "FAIL" if wrong else "PASS" if positive else "INSUFFICIENT"
    return dict(
        protocol=PROTOCOL,
        verdict=verdict,
        cases=len(cases),
        positive_optima=positive,
        zero_optima=len(cases) - positive,
        mismatches=wrong,
        records=records,
        cases_sha256=case_hash,
        all_equal=not wrong,
    )


def save(path, obj):
    raw = (json.dumps(obj, separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")
    if len(raw) > MAX_BYTES:
        raise ValueError("Output too large to verify")
    with path.open("xb") as stream:
        stream.write(raw)
    print(sha256(raw).hexdigest(), path)


def same_json(left, right):
    # Preserve integer and boolean types but ignore the order of JSON object keys.
    return json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True)


def archive(folder):
    """Recheck the six complete rehearsal artifacts archived before protocol v2."""
    index, _ = read(folder / "index.json", ARCHIVE_SHA256)
    seen = set()
    positive = 0
    for item in index:
        source = folder / item["run"]
        cases, digest = read(source / "cases.json", item["cases_sha256"])
        reply, frozen = read(source / "reply.json", item["reply_sha256"])
        original, _ = read(source / "report.json", item["report_sha256"])
        result = dict(**score(cases, reply, digest), reply_sha256=frozen)
        fields = (
            "cases",
            "positive_optima",
            "mismatches",
            "cases_sha256",
            "all_equal",
            "reply_sha256",
        )
        if result["verdict"] != "PASS" or not same_json(original, {k: result[k] for k in fields}):
            raise ValueError(f"Archived run {item['run']} failed recheck")
        seen.update(json.dumps(c, sort_keys=True) for c in cases)
        positive += result["positive_optima"]
    if len(seen) != 720 or len(index) != 6:
        raise ValueError("Incomplete archive or repeated cases")
    return dict(
        verdict="PASS",
        runs=len(index),
        cases=len(seen),
        positive_optima=positive,
        zero_optima=len(seen) - positive,
        mismatches=0,
    )


def run(args):
    if args.action == "archive":
        print(json.dumps(archive(args.folder), indent=2))
        return 0
    if args.action == "new":
        data = fresh()
        check_cases(data)
        save(args.cases, data)
        return 0
    if args.action == "freeze":
        _, digest = read(args.reply)
        print(digest)
        return 0
    if args.action == "seal":
        data, digest = read(args.cases)
        check_cases(data)
        print(digest)
        return 0
    data, digest = read(args.cases, args.cases_sha256)
    response, hash_reply = read(args.reply, args.reply_sha256)
    result = dict(**score(data, response, digest), reply_sha256=hash_reply)
    if args.action == "verify":
        saved, _ = read(args.report)
        if not same_json(saved, result):
            raise ValueError("Report differs from recomputation")
    else:
        save(args.report, result)
    print(
        result["verdict"],
        f"cases={result['cases']}",
        f"positive_optima={result['positive_optima']}",
        f"mismatches={len(result['mismatches'])}",
    )
    return {"PASS": 0, "FAIL": 1, "INSUFFICIENT": 3}[result["verdict"]]


def main():
    command = argparse.ArgumentParser(description=__doc__)
    sub = command.add_subparsers(dest="action", required=True)
    sub.add_parser("archive", help="Repeat six historical rehearsals offline").add_argument(
        "folder", type=Path
    )
    sub.add_parser("freeze", help="Record the reply digest before scoring").add_argument(
        "reply", type=Path
    )
    for name in ("new", "seal", "score", "verify"):
        p = sub.add_parser(name)
        p.add_argument("cases", type=Path)
        if name in {"score", "verify"}:
            p.add_argument("reply", type=Path)
            p.add_argument("report", type=Path)
            p.add_argument("--cases-sha256", required=True, help="Digest saved before submission")
            p.add_argument("--reply-sha256", required=True, help="Digest saved before scoring")
    args = command.parse_args()
    try:
        return run(args)
    except (OSError, ValueError, OverflowError, RecursionError) as exc:
        command.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
