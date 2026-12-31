"""Reproduce one saved trial, a pair of Actions archives or all 52 internal draws offline."""

import argparse
import json
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from scripts import blind, challenge
from scripts.verify_plan import fingerprint, unique

REFERENCE = Path(__file__).resolve().parents[1] / "benchmark/replication"
COMMIT = "51dbd5676b5fead2e17d845e2a6a1d607f5eb4e3ce7b61254ea9c5398a3580ec"
FROZEN = "9a38b37a4f0c7c7bdb5c07e211709df79b4e82378e163b23fe94b8e1c3b09c5a"
DRAWS = "3c1c780933b5ca4c129a57b78e1f6b91ef8481cd9ccbaa0410219eb4b773e876"
PLANS = ("seed.txt", "cases.json", "manifest.json", "predictions.json")
RESULTS = (*PLANS, "report.json")
MAX_FILE = 1 << 20


def read_trial(path, names):
    """Read only the named files, without unpacking a downloaded ZIP on disk."""
    if path.is_dir():
        data = {}
        for name in names:
            with (path / name).open("rb") as stream:
                data[name] = stream.read(MAX_FILE + 1)
            if len(data[name]) > MAX_FILE:
                raise ValueError(f"Oversized file: {name}")
        return data
    with ZipFile(path) as archive:
        if sorted(archive.namelist()) != sorted(names):
            raise ValueError(f"Missing, duplicate or unexpected file in {path.name}")
        if any(item.file_size > MAX_FILE for item in archive.infolist()):
            raise ValueError(f"Oversized file in {path.name}")
        return {name: archive.read(name) for name in names}


def check(path=REFERENCE, *, plans=None, commit=COMMIT, frozen=FROZEN):
    data = read_trial(path, RESULTS)
    if plans is not None:
        before = read_trial(plans, PLANS)
        for name in PLANS:
            if before[name] != data[name]:
                raise ValueError(f"Changed after freezing: {name}")
        commit = fingerprint(before["manifest.json"])
        frozen = fingerprint(before["predictions.json"])

    raw = regenerate(data["seed.txt"])
    if raw != data["cases.json"]:
        raise ValueError("seed.txt does not reproduce cases.json")
    if fingerprint(data["manifest.json"]) != commit:
        raise ValueError("Wrong manifest.json or precommit")
    if fingerprint(data["predictions.json"]) != frozen:
        raise ValueError("Wrong predictions.json or frozen digest")
    return replay(raw, commit, frozen, fingerprint(data["report.json"]))


def regenerate(seed):
    if len(seed) > 40 or not seed.endswith(b"\n") or not seed[:-1].isdigit():
        raise ValueError("Invalid seed.txt")
    number = int(seed)
    if number.bit_length() > 128 or seed != f"{number}\n".encode():
        raise ValueError("Invalid seed.txt")
    return (json.dumps(challenge.generate(number)) + "\n").encode()


def replay(raw, commit, frozen, expected_report):
    if fingerprint(blind.precommit(raw)) != commit:
        raise ValueError("Wrong manifest.json or precommit")
    predictions = blind.predict(raw, commit)
    if fingerprint(predictions) != frozen:
        raise ValueError("Wrong predictions.json or frozen digest")
    report = blind.score(raw, predictions, commit, frozen)
    if fingerprint((json.dumps(report, indent=2) + "\n").encode()) != expected_report:
        raise ValueError("report.json differs from exhaustive enumeration")
    records = report.pop("records")
    return {
        **report,
        "queries": report["eligible"] + report["excluded"],
        "states": sum(r["states"] for r in records),
        "joint_updates": sum(r["required"] > 1 for r in records),
    }


def check_series(path=REFERENCE / "draws.json"):
    """Replay all stored seeds against the original manifest, plan and report digests."""
    raw = path.read_bytes()
    if fingerprint(raw) != DRAWS:
        raise ValueError("draws.json differs from the published series")
    draws = json.loads(raw, object_pairs_hook=unique)
    for key in ("run", "seed"):
        if len({row[key] for row in draws}) != 52 or len(draws) != 52:
            raise ValueError(f"Expected 52 distinct values of {key}")
    totals = dict.fromkeys(
        ("cases", "queries", "states", "joint_updates", "excluded", "vulnerable", "controls"), 0
    )
    for row in draws:
        try:
            cases = regenerate((row["seed"] + "\n").encode())
            report = replay(cases, row["commit"], row["frozen"], row["report"])
        except ValueError as exc:
            raise ValueError(f"Run {row['run']}: {exc}") from exc
        for key in totals:
            totals[key] += report[key]
    return dict(verdict="PASS", draws=len(draws), **totals)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "trial", nargs="?", type=Path, help="Result folder or internal-replication.zip"
    )
    parser.add_argument("--plans", type=Path, help="Earlier frozen-plans.zip or its directory")
    parser.add_argument("--commit", help="Previously saved SHA-256 of manifest.json")
    parser.add_argument("--frozen", help="Previously saved SHA-256 of predictions.json")
    parser.add_argument("--series", action="store_true", help="Replay all 52 archived draws")
    args = parser.parse_args()
    if args.series and any((args.trial, args.plans, args.commit, args.frozen)):
        parser.error("--series runs the saved draws and accepts no external files or pins")
    pins = (args.commit, args.frozen)
    if args.trial is None:
        if args.plans or any(pins):
            parser.error("Pass a trial to use other plans or digests")
        options = {}
    elif args.plans and not any(pins):
        options = dict(path=args.trial, plans=args.plans)
    elif not args.plans and all(pins):
        options = dict(path=args.trial, commit=args.commit, frozen=args.frozen)
    else:
        parser.error("Supply either --plans or both --commit and --frozen")
    try:
        result = check_series() if args.series else check(**options)
        print(json.dumps(result, indent=2))
    except (OSError, ValueError, BadZipFile, RuntimeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
