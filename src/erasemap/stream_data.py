"""Fixed public data partitions and deterministic arrivals for the stream study."""

from __future__ import annotations

import gzip
from collections.abc import Mapping
from dataclasses import dataclass
from hashlib import sha256
from importlib.resources import files
from types import MappingProxyType
from typing import TypeAlias

from erasemap.continuation import INPUT_DIGEST, TRAIN, Cohort
from erasemap.neural_state import SHARDS, Samples, samples
from erasemap.ridge_state import Row

EMG_DIGEST = "8f4f1fc188852ba3dca3bf809199efc6ed243eab8fc9de3abb4b96dcbf7f71c5"
ROUNDS = 5
Block: TypeAlias = tuple[int, int]  # participant, session
Route: TypeAlias = tuple[Block, ...]
Routes: TypeAlias = tuple[Route, ...]


@dataclass(frozen=True)
class Stream:
    """Training schedule. A recovery reader can resolve blocks lazily."""

    name: str
    digest: str
    owners: tuple[int, ...]
    parts: Mapping[Block, Samples]
    test: Samples

    def sizes(self) -> dict[Block, int]:
        return {k: len(rows) for k, rows in self.parts.items()}

    def routes(self, keys: Route) -> Routes:
        if len(keys) != len(set(keys)) or not set(keys) <= set(self.parts):
            raise ValueError("Unregistered or duplicate training block")
        return tuple(tuple(k for k in keys if k[0] in self.owners[i::SHARDS])
                     for i in range(SHARDS))

    def arrivals(self, turn: int) -> Route:
        if type(turn) is not int or not 0 <= turn <= ROUNDS:
            raise ValueError("Invalid turn")
        if turn == 0:
            return tuple((owner, 1) for owner in self.owners)
        return tuple((owner, 2) for owner in self.owners[turn - 1::ROUNDS])

    def events(self, start: int) -> tuple[int, ...]:
        if type(start) is not int or start not in range(8):
            raise ValueError("Invalid starting position")
        return tuple(self.owners[(start + 7 * i) % len(self.owners)] for i in range(ROUNDS))


@dataclass(frozen=True)
class Data(Stream):
    def __post_init__(self) -> None:
        registered = {(p, s) for p in self.owners for s in (1, 2)}
        if self.parts.keys() != registered or len(set(self.owners)) != len(self.owners):
            raise ValueError("Invalid block inventory")
        object.__setattr__(self, "parts", MappingProxyType(dict(self.parts)))


def load_data(name: str) -> Data:
    parts: dict[Block, Samples] = {}
    if name == "har":
        har = Cohort.load()
        for owner, rows in har.people.items():
            half = len(rows) // 2
            parts[owner, 1] = samples(rows[:half])
            parts[owner, 2] = samples(rows[half:])
        return Data(name, INPUT_DIGEST, TRAIN, parts, samples(har.test))
    if name != "emg":
        raise ValueError("Unknown stream dataset")
    raw = gzip.decompress(files("erasemap").joinpath("emg_v1.csv.gz").read_bytes())
    if sha256(raw).hexdigest() != EMG_DIGEST:
        raise ValueError("EMG fixture changed")
    groups: dict[Block, list[list[Row]]] = {}
    held: list[Row] = []
    for line in raw.splitlines():
        p, session, _, digit, *features = map(int, line.split(b","))
        row = (digit, *features)
        if p > 24:
            held.append(row)
        else:
            groups.setdefault((p, session), [[] for _ in range(6)])[digit - 1].append(row)
    for key, classes in groups.items():
        parts_ordered = tuple(r for col in zip(*classes, strict=True) for r in col)
        parts[key] = samples(parts_ordered)
    return Data(name, EMG_DIGEST, tuple(range(1, 25)), parts, samples(tuple(held)))
