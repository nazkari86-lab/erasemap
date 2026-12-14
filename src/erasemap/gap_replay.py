"""Partial log experiment on stored CPU predictions. No network or optimizer access."""

from __future__ import annotations

import gzip
import json
from dataclasses import asdict
from functools import cache
from hashlib import sha256
from pathlib import Path
from typing import Any

from erasemap.gap_audit import assess, design

SEEDS = (1877, 1949, 2017, 2081)
ARMS = ("passive", "coast", "ordinary")
FIELDS = ("seed", "speaker", "first", "second", "source", "scope", "budget", "change")
BANK = Path(__file__).with_name("gap-torch-v1.json.gz")
HASH = "7bcc8f2478df7b2e3e24bf791d6727b40734fd819095f268789ee098bb79127d"
LOCK = "4cb58b33f67ec608136865f76671572ae5990f5e408c477345513c3407bd2774"
CORPUS = "c680098f5d2355ba7cc4bd8b0ca9e0a24c00ebe3b4c552208889a4d28d4fbc2b"


@cache
def dataset() -> list[dict[str, Any]]:
    raw = gzip.decompress(BANK.read_bytes())
    if sha256(raw).hexdigest() != HASH:
        raise ValueError("Stored responses changed")
    bank = json.loads(raw)
    if bank["protocol"] != LOCK or bank["data"] != CORPUS or bank["torch"] != "2.12.0":
        raise ValueError("Study identity mismatch")
    rows: list[dict[str, Any]] = bank["cases"]
    actual = [(row["seed"], row["speaker"], row["first"]) for row in rows]
    if actual != [(seed, i, f) for seed in SEEDS for i in range(6) for f in range(8)]:
        raise ValueError("Incomplete study")
    return rows


def inspect_case(fields: dict[str, str]) -> dict[str, object]:
    options = (
        SEEDS,
        range(1, 7),
        range(1, 9),
        range(1, 9),
        ("clean", "stale"),
        ("known", "gap", "incomplete"),
        (4, 8, 16),
        (0, 1),
    )
    if set(fields) != set(FIELDS) or any(
        fields[k] not in tuple(map(str, values)) for k, values in zip(FIELDS, options, strict=True)
    ):
        raise ValueError("Unknown replay context")
    seed, speaker, first, second = (int(fields[k]) for k in FIELDS[:4])
    budget, change = int(fields["budget"]), int(fields["change"])
    case = dataset()[48 * SEEDS.index(seed) + 8 * (speaker - 1) + first - 1]
    reports = []
    for arm in ARMS:
        data = case[arm]
        plan, _ = design(data["clean"], data["shadows"])
        row = data[fields["source"]][second - 1]
        trace = plan.run(
            lambda j, row=row, prefix=plan.prefix[0]: (row[j] + change * (j == prefix)) % 10,
            budget,
        )["trace"]
        coords = [item["point"] for item in trace]
        actual = [item["label"] for item in trace]
        paths = [second] if fields["scope"] == "known" else list(range(1, 9))
        matrix = [[plan.clean[p - 1][j] for j in coords] for p in paths]
        verdict = assess(actual, matrix, 1, complete=fields["scope"] != "incomplete")
        reports.append(
            dict(
                arm=arm,
                paths=paths,
                observed=actual,
                matrix=matrix,
                points=coords,
                **asdict(verdict),
            )
        )
    return {
        "schema": "erasemap.gap.v1",
        "fields": fields.copy(),
        "arms": reports,
        "bank": HASH,
        "protocol": LOCK,
        "tolerance": 1,
    }
