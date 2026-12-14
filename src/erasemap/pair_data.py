"""Public acceleration features and a strict small CSV contract for local copies."""

from __future__ import annotations

import csv
import gzip
import re
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
from io import StringIO
from pathlib import Path

from erasemap.continuation import TRAIN, Cohort
from erasemap.pair_archive import N, Ring
from erasemap.ridge_state import Rows, Statistics

MHEALTH = "ad36a3bab305e928cb8f204550cff4abede99909512a1f19e9faa78720d71807"
LOCK = "57bb6e6742af3f2e64f68f8fa6a022b74d78aba5e67f712c957e56db48bab6b9"


@dataclass(frozen=True)
class Dataset:
    ids: Ring
    train: tuple[Rows, ...]
    test: Rows
    classes: int

    @property
    def counts(self) -> Ring:
        return tuple(map(len, self.train))

    def block(self, rows: Rows) -> Statistics:
        return Statistics.from_rows(rows, len(self.test[0]) - 1, self.classes)


@lru_cache(maxsize=4)
def public(name: str) -> Dataset:
    if name == "chest":
        raw = gzip.decompress(Path(__file__).with_name("chest-v1.csv.gz").read_bytes())
        expected = "3a3fb6bb93843d3bb6fcca60f8fec5f7f1083f5e607b10966103b46a101af116"
        if sha256(raw).hexdigest() != expected:
            raise ValueError("UCI chest features changed")
        groups: list[list[tuple[int, ...]]] = [[] for _ in range(15)]
        for line in raw.splitlines():
            owner, *fields = map(int, line.split(b","))
            groups[owner - 1].append(tuple(fields))
        return Dataset(
            tuple(range(1, 9)),
            tuple(tuple(rows) for rows in groups[:8]),
            tuple(r for group in groups[8:] for r in group),
            7,
        )
    if name == "har":
        people = Cohort.load()
        return Dataset(TRAIN[:N], tuple(people.people[i] for i in TRAIN[:N]), people.test, 6)
    if name == "emg":
        from erasemap.stream_data import EMG_DIGEST

        raw = gzip.decompress(Path(__file__).with_name("emg_v1.csv.gz").read_bytes())
        if sha256(raw).hexdigest() != EMG_DIGEST:
            raise ValueError("EMG changed")
        owners: list[list[tuple[int, ...]]] = [[] for _ in range(10)]
        for line in raw.splitlines():
            person, _, _, *row = map(int, line.split(b","))
            if 1 <= person <= 10:
                owners[person - 1].append((row[0], *(round(x / 4) for x in row[1:])))
        return Dataset(
            tuple(range(1, 9)),
            tuple(tuple(rows) for rows in owners[:8]),
            tuple(owners[8] + owners[9]),
            6,
        )
    if name != "mhealth":
        raise ValueError("Unknown dataset")
    raw = gzip.decompress(Path(__file__).with_name("mhealth-v1.csv.gz").read_bytes())
    if sha256(raw).hexdigest() != MHEALTH:
        raise ValueError("MHEALTH changed")
    parts: list[list[tuple[int, ...]]] = [[] for _ in range(10)]
    for line in raw.splitlines():
        i, *row = map(int, line.split(b","))
        parts[i - 1].append(tuple(row))
    return Dataset(
        tuple(range(1, 9)), tuple(tuple(p) for p in parts[:8]), tuple(parts[8] + parts[9]), 12
    )


def custom(text: str) -> Dataset:
    if not text or len(text.encode()) > 1_500_000 or "\0" in text:
        raise ValueError("Invalid CSV")
    data = csv.reader(StringIO(text.lstrip("\ufeff")), strict=True)
    header = next(data, [])
    d = len(header) - 2
    if not 1 <= d <= 32 or header != ["owner", "class", *(f"x{j + 1}" for j in range(d))]:
        raise ValueError("Invalid columns")
    parts: dict[int, list[tuple[int, ...]]] = {}
    classes = set()
    for i, line in enumerate(data):
        if (
            i >= 6000
            or len(line) != d + 2
            or any(re.fullmatch(r"-?(0|[1-9][0-9]{0,5})", s) is None for s in line)
        ):
            raise ValueError("Invalid fields")
        owner, label, *values = map(int, line)
        if not 1 <= owner <= 10 or not 1 <= label <= 16 or any(abs(x) > 10000 for x in values):
            raise ValueError("Value out of range")
        parts.setdefault(owner, []).append((label, *values))
        if owner <= 8:
            classes.add(label)
    if (
        set(parts) != set(range(1, 11))
        or len(classes) < 2
        or classes != set(range(1, len(classes) + 1))
    ):
        raise ValueError("Missing owner or class")
    train = tuple(tuple(parts[i]) for i in range(1, 9))
    test = tuple(parts[9] + parts[10])
    if any(r[0] not in classes for r in test):
        raise ValueError("Unknown control class")
    return Dataset(tuple(range(1, 9)), train, test, len(classes))
