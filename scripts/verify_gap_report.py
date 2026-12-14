"""Validate arithmetic of a downloaded gap report, not the origin of live answers."""

import argparse
import json
import re
from hashlib import sha256
from pathlib import Path

from erasemap import consensus_replay
from erasemap.gap_audit import matched_pairs
from erasemap.gap_replay import inspect_case
from scripts.verify_gap_witness import minimum


def canonical(obj):
    return json.dumps(obj, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()


def check(report):
    if report["schema"] == "erasemap.consensus.v1":
        if canonical(consensus_replay.inspect_case(report["fields"])) != canonical(report):
            raise ValueError("Changed hand study")
        for a in report["arms"]:
            if a["status"] != "UNVERIFIED" and a["witness"] != minimum(
                a["observed"], a["matrix"], 1
            ):
                raise ValueError("Invalid evidence")
        return "HAND_GRID" if report["rounded"] else "HAND_FULL"
    if report["schema"] == "erasemap.gap.v1":
        expected = inspect_case(report["fields"])
        if canonical(expected) != canonical(report):
            raise ValueError("Replay differs")
        for a in report["arms"]:
            if a["status"] != "UNVERIFIED":
                if minimum(a["observed"], a["matrix"], 1) != a["witness"]:
                    raise ValueError("Invalid evidence")
        return report["dataset"].upper() + "_REPLAY"
    pairs = report["schema"] == "erasemap.live-gap.v2"
    if (not pairs and report["schema"] != "erasemap.live-gap.v1") or set(report) != {
        *(["pairs"] if pairs else []),
        "schema",
        "copy",
        "live",
        "input_digest",
        "tolerance",
        "observed",
        "matrix",
        "status",
        "possible",
        "witness",
        "complete",
        "distances",
        "calls",
    }:
        raise ValueError("Unknown format")
    if (
        type(report["complete"]) is not bool
        or not re.fullmatch("sha256:[0-9a-f]{64}", report["input_digest"])
        or type(report["calls"]) is not int
        or report["calls"] != 4
        or report["live"] == report["copy"]
        or not all(
            type(n) is str and n and n.isprintable() and n.strip() == n and len(n) <= 120
            for n in (report["live"], report["copy"])
        )
    ):
        raise ValueError("Invalid metadata")
    y, rows, t = (report[k] for k in ("observed", "matrix", "tolerance"))
    witness = minimum(y, rows, t)
    distances = [sum(a != b for a, b in zip(y, r, strict=True)) for r in rows]
    possible = [i for i, n in enumerate(distances) if n <= t]
    if not report["complete"]:
        status = "UNVERIFIED"
        witness = None
    else:
        status = "INCONCLUSIVE" if possible else "INCONSISTENT"
    for field, value in (
        ("distances", distances),
        ("possible", possible),
        ("status", status),
        ("witness", witness),
    ):
        if canonical(report[field]) != canonical(value):
            raise ValueError("Inconsistent " + field)
    if pairs and canonical(report["pairs"]) != canonical(matched_pairs(y, rows)):
        raise ValueError("Invalid disjoint pairs")
    return "ARITHMETIC_ONLY " + status


def read(raw):
    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError("Duplicate key")
        return dict(pairs)

    if len(raw) > 262144:
        raise ValueError("File too large")
    return check(json.loads(raw, object_pairs_hook=unique))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("report", type=Path)
    p.add_argument("--sha256", help="optional separately saved digest of the original file")
    args = p.parse_args()
    try:
        with args.report.open("rb") as f:
            raw = f.read(262145)
        if args.sha256 is not None and sha256(raw).hexdigest() != args.sha256:
            raise ValueError("Digest mismatch")
        print(read(raw))
    except (ValueError, KeyError, OSError, TypeError, OverflowError, RecursionError):
        raise SystemExit("Invalid report or digest") from None


if __name__ == "__main__":
    main()
