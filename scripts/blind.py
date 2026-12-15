"""Freeze a case set, predict with the public scheduler, then audit the frozen plans."""

import argparse
import json
import math
from pathlib import Path

from erasemap import publication
from scripts import verify_plan
from scripts.verify_plan import fingerprint, stable_json, unique

SCHEDULER = "1e6116f7c898758ef04a132f6b2613e80079a80f32c4f47600383978ccecc6d1"
ORACLE = "c9c33a6bbf2aed169bbf6b514fe5e0f0e145214f650a63f19fdf086a68a1e155"
QUERIES = ("included", "excluded", "vulnerable")


def _cases(raw):
    cases = json.loads(raw, object_pairs_hook=unique)
    if not isinstance(cases, list) or not cases:
        raise ValueError("Expected a nonempty case array")
    seen = set()
    for c in cases:
        if not isinstance(c, dict) or c.keys() != {"id", "old", "clean", "k"}:
            raise ValueError("Expected only id, old, clean, k")
        key, a, b, k = c["id"], c["old"], c["clean"], c["k"]
        if not isinstance(key, str) or not key.strip() or key in seen:
            raise ValueError("Missing or duplicate case ID")
        seen.add(key)
        if not (
            isinstance(a, list)
            and isinstance(b, list)
            and 1 <= len(a) == len(b) <= 12
            and isinstance(a[0], list)
            and type(k) is int
            and 1 <= k <= len(a[0]) <= 9
            and all(
                isinstance(row, list)
                and len(row) == len(a[0])
                and all(type(x) in (int, float) and math.isfinite(x) for x in row)
                for row in a + b
            )
        ):
            raise ValueError(f"{key!r}: invalid input for enumeration")
    return cases


def _prepare(raw):
    if fingerprint(Path(publication.__file__).read_bytes()) != SCHEDULER:
        raise ValueError("Scheduler pin mismatch")
    if fingerprint(Path(verify_plan.__file__).read_bytes()) != ORACLE:
        raise ValueError("Oracle pin mismatch")
    cases = _cases(raw)
    manifest = dict(
        protocol="erasemap-blind-v1",
        cases=len(cases),
        inputs=fingerprint(raw),
        scheduler=SCHEDULER,
        oracle=ORACLE,
        evaluator=fingerprint(Path(__file__).read_bytes()),
    )
    return cases, stable_json(manifest) + b"\n"


def precommit(raw):
    return _prepare(raw)[1]


def _locked(raw, commit):
    cases, manifest = _prepare(raw)
    if fingerprint(manifest) != commit:
        raise ValueError("Precommit mismatch")
    return cases


def predict(raw, commit):
    results = []
    for c in _locked(raw, commit):
        plan = publication.schedule(c["old"], c["clean"], c["k"])
        results.append({"id": c["id"], **{k: plan[k] for k in ("groups", *QUERIES)}})
    return stable_json(dict(commit=commit, results=results)) + b"\n"


def _indices(row):
    return isinstance(row, list) and all(type(i) is int for i in row)


def _audit(case, result):
    if (
        not isinstance(result, dict)
        or result.keys() != {"id", "groups", *QUERIES}
        or result["id"] != case["id"]
        or not all(_indices(result[key]) for key in QUERIES)
        or not isinstance(result["groups"], list)
        or not all(_indices(group) for group in result["groups"])
    ):
        raise ValueError("Invalid result or mismatched ID")
    # The oracle checks exact query sets, all transitions and the minimax width.
    return verify_plan.oracle(case, result)


def score(raw, predictions, commit, frozen):
    cases = _locked(raw, commit)
    if fingerprint(predictions) != frozen:
        raise ValueError("Frozen prediction hash mismatch")
    doc = json.loads(predictions, object_pairs_hook=unique)
    if (
        not isinstance(doc, dict)
        or doc.keys() != {"commit", "results"}
        or doc["commit"] != commit
        or not isinstance(doc["results"], list)
        or len(doc["results"]) != len(cases)
    ):
        raise ValueError("Wrong precommit or incomplete result set")
    records = []
    for case, result in zip(cases, doc["results"], strict=True):
        try:
            checked = _audit(case, result)
        except ValueError as exc:
            raise ValueError(f"{case['id']!r}: {exc}") from exc
        predicted = max(map(len, result["groups"]), default=0)
        records.append(dict(id=case["id"], predicted=predicted, **checked))
    eligible = sum(r["eligible"] for r in records)
    vulnerable = sum(r["vulnerable"] for r in records)
    if not eligible:
        raise ValueError("Insufficient evidence: no eligible queries")
    if not vulnerable:
        raise ValueError("Insufficient evidence: no vulnerable states")
    return dict(
        verdict="PASS",
        commit=commit,
        frozen=frozen,
        cases=len(records),
        eligible_cases=sum(r["eligible"] > 0 for r in records),
        eligible=eligible,
        excluded=sum(len(c["old"]) for c in cases) - eligible,
        vulnerable=vulnerable,
        controls=eligible - vulnerable,
        records=records,
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("precommit", "predict", "score"):
        step = commands.add_parser(name)
        step.add_argument("cases", type=Path)
        if name != "precommit":
            step.add_argument("--commit", required=True, help="Saved SHA-256 of precommit")
        if name == "score":
            step.add_argument("predictions", type=Path)
            step.add_argument("--frozen", required=True, help="Saved SHA-256 of predictions")
        else:
            step.add_argument("--out", required=True, type=Path, help="New file only")
    args = parser.parse_args(argv)
    try:
        raw = args.cases.read_bytes()
        if args.command == "score":
            report = score(raw, args.predictions.read_bytes(), args.commit, args.frozen)
            print(json.dumps(report, indent=2))
            return
        data = precommit(raw) if args.command == "precommit" else predict(raw, args.commit)
        with args.out.open("xb") as stream:
            stream.write(data)
        print(fingerprint(data))
    except (OSError, ValueError, OverflowError, RecursionError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
