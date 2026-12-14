"""Partial log experiment on stored CPU predictions. No network or optimizer access."""

from __future__ import annotations

import gzip
import json
from dataclasses import asdict
from functools import cache
from hashlib import sha256
from pathlib import Path
from typing import Any

from erasemap.gap_audit import assess, design, joint

DIGIT_LOCK = "e1873c539400fa0f999ce5e564d0963d67a8523402f79c2429a666ba64b28a80"
DIGIT_DATA = "0d7b054fea010270e9b3f06411c654c5e59547732ad626381980baffe0a23fb0"
DIGIT_SEEDS = (2083, 2099, 2111, 2129)
DIGIT_HASH = "7f0a66927e3e4226444fdf6f7f177fb8b9793596fa382a97499fecaf044da02d"
DIGIT_BANK = Path(__file__).with_name("gap-digits-v1.json.gz")
SEEDS = (1877, 1949, 2017, 2081)
ARMS = ("passive", "coast", "ordinary")
FIELDS = ("seed", "speaker", "first", "second", "source", "scope", "budget", "change")
BANK = Path(__file__).with_name("gap-torch-v1.json.gz")
HASH = "7bcc8f2478df7b2e3e24bf791d6727b40734fd819095f268789ee098bb79127d"
LOCK = "4cb58b33f67ec608136865f76671572ae5990f5e408c477345513c3407bd2774"
CORPUS = "c680098f5d2355ba7cc4bd8b0ca9e0a24c00ebe3b4c552208889a4d28d4fbc2b"


@cache
def dataset(digits: bool = False) -> list[dict[str, Any]]:
    path, digest, protocol, corpus, seeds, count, unit = (
        (DIGIT_BANK, DIGIT_HASH, DIGIT_LOCK, DIGIT_DATA, DIGIT_SEEDS, 8, "block")
        if digits
        else (BANK, HASH, LOCK, CORPUS, SEEDS, 6, "speaker")
    )
    raw = gzip.decompress(path.read_bytes())
    if sha256(raw).hexdigest() != digest:
        raise ValueError("Stored responses changed")
    bank = json.loads(raw)
    if bank["protocol"] != protocol or bank["data"] != corpus or bank["torch"] != "2.12.0":
        raise ValueError("Study identity mismatch")
    rows: list[dict[str, Any]] = bank["cases"]
    actual = [(row["seed"], row[unit], row["first"]) for row in rows]
    if actual != [(seed, i, f) for seed in seeds for i in range(count) for f in range(8)]:
        raise ValueError("Incomplete study")
    return rows


def inspect_case(fields: dict[str, str]) -> dict[str, object]:
    digits = fields.get("seed") in tuple(map(str, DIGIT_SEEDS))
    seeds, n = (DIGIT_SEEDS, 8) if digits else (SEEDS, 6)
    options = (
        seeds,
        range(1, n + 1),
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
    case = dataset(digits)[8 * n * seeds.index(seed) + 8 * (speaker - 1) + first - 1]
    reports = []
    for arm in (*ARMS, "joint"):
        data = joint(case) if arm == "joint" else case[arm]
        plan, _ = design(data["clean"], data["shadows"])
        row = data[fields["source"]][second - 1]

        def answer(j: int, row: list[int] = row, first_point: int = plan.prefix[0]) -> int:
            return (row[j] + change * (j == first_point)) % 10

        trace = plan.run(answer, budget)["trace"]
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
                before_width=len(case["passive"]["clean"][0]) if arm == "joint" else None,
                **asdict(verdict),
            )
        )
    return {
        "schema": "erasemap.gap.v1",
        "fields": fields.copy(),
        "arms": reports,
        "dataset": "optdigits" if digits else "fsdd",
        "bank": DIGIT_HASH if digits else HASH,
        "protocol": DIGIT_LOCK if digits else LOCK,
        "tolerance": 1,
    }
