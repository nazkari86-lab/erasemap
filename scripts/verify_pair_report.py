"""Replay a local result from original inputs, including an independent direct fit."""

import argparse
import csv
import json
from pathlib import Path

from erasemap.cohort_head import Head, fit
from erasemap.pair_data import custom, public
from erasemap.pair_replay import inspect_case, labels
from erasemap.ridge_state import gap
from experiments.run_pair_models import matches
from scripts.verify_normalized_head import reference


def unique(items):
    if len(dict(items)) != len(items):
        raise ValueError("Duplicate key")
    return dict(items)


def check(raw, source=""):
    if not 0 < len(raw) <= 32768 or len(source.encode()) > 1500000:
        raise ValueError("Invalid size")
    report = json.loads(raw, object_pairs_hook=unique)
    params = report["fields"]
    if (
        not isinstance(params, dict)
        or "csv" in params
        or not all(type(x) is str for x in params.values())
    ):
        raise ValueError("Unknown request")
    wanted = inspect_case(dict(params, csv=source))
    if not matches(json.loads(json.dumps(wanted)), report):
        raise ValueError("Different observations")
    data = custom(source) if source else public(params["dataset"])
    excluded = set(map(int, params["excluded"].split(",")))
    keep = tuple(
        row
        for owner, rows in zip(data.ids, data.train, strict=True)
        if owner not in excluded
        for row in rows
    )
    for rows in (keep, keep + keep[:32]):
        direct = Head(*reference(rows, data.classes))
        standard = fit(data.block(rows))
        scores = direct.scores(data.test)
        measured = standard.scores(data.test)
        if max(gap(scores, measured), gap(direct.weights, standard.weights)) > 1e-8 or labels(
            scores
        ) != labels(measured):
            raise ValueError("QR mismatch")
    return "MATCH_WITH_DIRECT_REFIT"


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("report", type=Path)
    p.add_argument("--csv", type=Path)
    args = p.parse_args()
    try:
        with args.report.open("rb") as f:
            raw = f.read(32769)
        source = ""
        if args.csv:
            with args.csv.open("rb") as f:
                source = f.read(1500001).decode("utf-8")
        print(check(raw, source))
    except (OSError, ValueError, TypeError, RecursionError, KeyError, OverflowError, csv.Error):
        raise SystemExit("Invalid report, dataset or comparison") from None
