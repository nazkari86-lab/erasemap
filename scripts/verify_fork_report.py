"""Recompute a local fork report from the original inputs, without storing the inputs."""

import argparse
import csv
import json
import math
from copy import deepcopy
from pathlib import Path

from erasemap.fork_panel import inspect_case
from erasemap.proof_bundle import canonical_json


def unique(pairs):
    if len(pairs) != len(dict(pairs)):
        raise ValueError("duplicate field")
    return dict(pairs)


def check(raw, source="", packet="", pin=""):
    if not 0 < len(raw) <= 32768:
        raise ValueError("report size")
    obj = json.loads(raw, object_pairs_hook=unique)
    if not isinstance(obj, dict) or not isinstance(obj.get("fields"), dict):
        raise ValueError("malformed report")
    args = obj["fields"]
    if set(args) != {"dataset", "excluded", "fault", "places"}:
        raise ValueError("incorrect fields")
    expected = inspect_case(dict(args, csv=source, packet=packet, digest=pin))
    copy = deepcopy(obj)
    for kind, row in expected["methods"].items():
        energy = copy["methods"][kind]["energy"]
        if type(energy) not in (int, float) or energy != row["energy"]:
            raise ValueError("probe energy mismatch")
        copy["methods"][kind]["energy"] = row["energy"]
        x = copy["methods"][kind]["error"]
        y = row["error"]
        if y is not None:
            if (
                type(x) not in (int, float)
                or x < 0
                or not math.isfinite(x)
                or (x <= 1e-8) != (y <= 1e-8)
                or not math.isclose(x, y, rel_tol=1e-5, abs_tol=1e-12)
            ):
                raise ValueError("error mismatch")
            copy["methods"][kind]["error"] = y
    if canonical_json(copy) != canonical_json(expected):
        raise ValueError("different observations")
    return expected["exact"]


def bounded(path, cap):
    if not path:
        return b""
    with path.open("rb") as stream:
        raw = stream.read(cap + 1)
    if not 0 < len(raw) <= cap:
        raise ValueError("input size")
    return raw


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("report", type=Path)
    parser.add_argument("--csv", type=Path)
    parser.add_argument("--packet", type=Path)
    parser.add_argument("--pin", default="")
    args = parser.parse_args()
    try:
        status = check(
            bounded(args.report, 32768),
            bounded(args.csv, 1500000).decode(),
            bounded(args.packet, 40000).decode("ascii"),
            args.pin,
        )
    except (
        ValueError,
        KeyError,
        TypeError,
        RecursionError,
        OverflowError,
        ArithmeticError,
        OSError,
        csv.Error,
    ):
        raise SystemExit("Invalid inputs or report mismatch") from None
    print("REPLAY_MATCH. Retained moments:", status)
