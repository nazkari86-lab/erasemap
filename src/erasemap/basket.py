"""Small reproducible online pairwise ranking task. Immutable Adam state per item row."""

from __future__ import annotations

import gzip
from dataclasses import dataclass, replace
from functools import lru_cache
from hashlib import sha256
from importlib.resources import files
from math import exp, sqrt
from struct import Struct
from typing import Any

from erasemap.row_replay import Cache, Event, Events, Plan, RowIndex, Version, execute, layout, plan

SPLIT = 1536
SEED = 41
D = 8
FORMAT = Struct(">24dQ")
ZERO = (0.0,) * D
DATA = {
    "click": "049d0fcbf7ac2aeb20cb42acdeb1d1d845ba0158a880d891ceaeddef7109c635",
    "retail": "2183d18b15080dd141a762c760ef156747c7aa0c2e72a90abf5d13c2544df32e",
}
Vector = tuple[float, ...]


def event(a: int, b: int) -> Event:
    c = int.from_bytes(sha256(f"negative:{a}/{b}".encode()).digest()[:2], "big") % 4096
    while c in (a, b):
        c = (c + 1) % 4096
    return a, 4096 + b, 4096 + c


@dataclass(frozen=True, slots=True)
class Row:
    w: Vector
    m: Vector = ZERO
    v: Vector = ZERO
    count: int = 0

    def pack(self) -> bytes:
        return FORMAT.pack(*self.w, *self.m, *self.v, self.count)

    def advance(self, g: Vector, clock: int | None = None) -> Row:
        t = self.count + 1 if clock is None else clock
        m = tuple(0.9 * x + 0.1 * y for x, y in zip(self.m, g, strict=True))
        v = tuple(0.999 * x + 0.001 * y * y for x, y in zip(self.v, g, strict=True))
        a, b = 0.02 / (1 - 0.9**t), 1 - 0.999**t
        w = tuple(x - a * y / (sqrt(z / b) + 1e-8) for x, y, z in zip(self.w, m, v, strict=True))
        return Row(w, m, v, t)


@lru_cache(maxsize=8192)
def init(r: int) -> Row:
    h = sha256(f"basket/1/{SEED}/{r}".encode()).digest()
    return Row(tuple((x - 127.5) / 1024 for x in h[:D]))


def score(context: Vector, pos: Vector, neg: Vector) -> float:
    # Keep the original left-to-right order across CPython versions.
    total = 0.0
    for x, p, n in zip(context, pos, neg, strict=True):
        total += x * (p - n)
    return total


def joint(states: tuple[Row, ...], clock: int | None = None) -> tuple[Row, ...]:
    a, b, c = states
    q = -1 / (1 + exp(score(a.w, b.w, c.w)))
    da = tuple(q * (x - y) for x, y in zip(b.w, c.w, strict=True))
    db = tuple(q * x for x in a.w)
    return a.advance(da, clock), b.advance(db, clock), c.advance(tuple(-x for x in db), clock)


Model = dict[int, Row]


def step(state: Model, rows: Event, clock: int | None = None) -> Model:
    return dict(zip(rows, joint(tuple(state[r] for r in rows), clock), strict=True))


def digest(state: Model) -> str:
    return sha256(
        b"".join(r.to_bytes(2, "big") + state[r].pack() for r in sorted(state))
    ).hexdigest()


@dataclass(frozen=True)
class History:
    owners: tuple[int, ...]
    train: Events
    test: tuple[tuple[int, Event], ...]

    def remove(self, owner: int) -> frozenset[int]:
        return frozenset(i for i, x in enumerate(self.owners) if x == owner)

    def examples(self) -> list[int]:
        options = sorted(set(self.owners))
        return [options[i * (len(options) - 1) // 15] for i in range(16)]


@lru_cache(maxsize=2)
def load(source: str) -> History:
    if source not in DATA:
        raise ValueError("Unknown source")
    raw = gzip.decompress(files("erasemap").joinpath(f"basket-{source}.csv.gz").read_bytes())
    if sha256(raw).hexdigest() != DATA[source]:
        raise ValueError("Invalid data checksum")
    pairs = []
    for line in raw.splitlines():
        owner, a, b = map(int, line.split(b","))
        pairs.append((owner, event(a, b)))
    return History(
        tuple(o for o, _ in pairs[:SPLIT]),
        tuple(e for _, e in pairs[:SPLIT]),
        tuple(pairs[SPLIT:]),
    )


@dataclass(frozen=True)
class Archive:
    source: str
    current: Model
    records: dict[Version, bytes]
    trusted: dict[Version, bytes]

    def read(self, key: Version) -> Row:
        raw = self.records[key]
        if sha256(raw).digest() != self.trusted[key]:
            raise ValueError("Invalid checkpoint")
        v = FORMAT.unpack(raw)
        return Row(v[:D], v[D : 2 * D], v[2 * D : -1], v[-1])


def train(
    data: History, removed: frozenset[int], save: Cache = frozenset()
) -> tuple[Model, dict[Version, bytes]]:
    state = {r: init(r) for e in data.train for r in e}
    records = {}
    for i, e in enumerate(data.train):
        if i not in removed:
            state.update(step(state, e))
            for r in e:
                if (i, r) in save:
                    records[i, r] = state[r].pack()
    return state, records


@lru_cache(maxsize=2)
def bank(source: str) -> Archive:
    data = load(source)
    state, records = train(data, frozenset(), layout(data.train, 1))
    return Archive(source, state, records, {k: sha256(v).digest() for k, v in records.items()})


@lru_cache(maxsize=2)
def links(source: str) -> RowIndex:
    return RowIndex.compile(load(source).train)


def indexed(
    data: History, removed: frozenset[int], archive: Archive, index: RowIndex
) -> tuple[Model, tuple[int, ...], int]:
    start, replay = index.select(removed)
    state = {r: init(r) if i < 0 else archive.read((i, r)) for r, i in start.items()}
    for i in replay:
        state.update(step(state, data.train[i]))
    return state, replay, sum(i >= 0 for i in start.values())


def restore(data: History, owner: int, archive: Archive, stride: int) -> tuple[Model, Plan]:
    if data != load(archive.source):
        raise ValueError("Wrong training history")
    deleted = data.remove(owner)
    if not deleted:
        raise ValueError("Owner absent")
    keys = layout(data.train, stride).intersection(archive.records)
    spec = plan(data.train, deleted, keys)

    def update(i: int, rows: tuple[Row, ...]) -> tuple[Row, ...]:
        if i in deleted:
            raise ValueError("Removed event")
        return joint(rows)

    return execute(data.train, spec, init, update, archive.read), spec


def metrics(model: Model, tests: Events) -> tuple[float, ...]:
    return tuple(score(*(model.get(r, init(r)).w for r in rows)) for rows in tests)


def compare_models(current: Model, clean: Model, test: Events, future: Event) -> dict[str, Any]:
    original = metrics(clean, test)
    future_model = clean | step(clean, future)
    reference = metrics(future_model, test)
    stale = {r: replace(current[r], w=x.w) for r, x in clean.items()}
    reset = {r: Row(x.w) for r, x in clean.items()}

    def changes(state: Model) -> dict[str, Any]:
        before = metrics(state, test)
        updated = state | step(state, future)
        after = metrics(updated, test)
        return dict(
            same_weights=all(row.w == clean[r].w for r, row in state.items()),
            same_state=digest(state) == digest(clean),
            same_next=digest(updated) == digest(future_model),
            before=sum(x != y for x, y in zip(before, original, strict=True)),
            after=sum(x != y for x, y in zip(after, reference, strict=True)),
            flips=sum((x > 0) != (y > 0) for x, y in zip(after, reference, strict=True)),
            next_rows=sum(updated[r].w != future_model[r].w for r in future),
        )

    def accuracy(state: Model) -> float:
        return sum(1 if x > 0 else 0.5 if x == 0 else 0 for x in metrics(state, test)) / len(test)

    return dict(
        old=changes(current),
        stale=changes(stale),
        reset=changes(reset),
        test_size=len(test),
        accuracy=accuracy(clean),
        initial=accuracy({}),
    )


def run_basket(source: str, owner: int, stride: int = 1) -> dict[str, Any]:
    data = load(source)
    if (
        type(owner) is not int
        or not data.remove(owner)
        or type(stride) is not int
        or stride not in (0, 1, 4)
    ):
        raise ValueError("Invalid selection")
    archive = bank(source)
    skipped = data.remove(owner)
    if stride == 1:
        try:
            restored, schedule, nread = indexed(data, skipped, archive, links(source))
            affected = schedule
        except KeyError:
            restored, spec = restore(data, owner, archive, stride)
            schedule, affected, nread = spec.replay, spec.affected, len(spec.reads)
    else:
        restored, spec = restore(data, owner, archive, stride)
        schedule, affected, nread = spec.replay, spec.affected, len(spec.reads)
    clean, _ = train(data, skipped)
    first = next(i for i in range(len(data.train)) if i not in skipped)
    update = affected[0] if affected else first
    future = data.train[update]
    after = digest(clean | step(clean, future))
    if digest(restored) != digest(clean) or digest(restored | step(restored, future)) != after:
        raise ValueError("Model mismatch")
    test = tuple(e for u, e in data.test if u != owner)
    repeated = frozenset(schedule)
    ledger = [
        "delete" if i in skipped else "replay" if i in repeated else "reuse"
        for i in range(len(data.train))
    ]
    buckets = [ledger[i : i + 32] for i in range(0, len(ledger), 32)]
    return dict(
        schema="erasemap.basket.1",
        source=source,
        owner=owner,
        seed=SEED,
        stride=stride,
        removed=len(skipped),
        rows=len(clean),
        events=len(data.train),
        future=update + 1,
        shared=len(affected),
        replay=len(schedule),
        history=[{k: b.count(k) for k in ("delete", "replay", "reuse")} for b in buckets],
        payload=FORMAT.size * len(layout(data.train, stride)),
        reads=nread,
        suffix=len(data.train) - min(skipped) - len(skipped),
        scratch=len(data.train) - len(skipped),
        reference=digest(clean),
        restored=digest(restored),
        after=after,
        **compare_models(archive.current, clean, test, future),
    )


def global_clock_counterexample() -> bool:
    """Two disjoint events, but the second has a different bias correction after erasure."""
    a, b = event(1, 2), event(7, 8)
    if set(a) & set(b):
        raise ValueError("Expected disjoint rows")
    base = {r: init(r) for r in a + b}
    full = base | step(base, a, 1)
    old = step(full, b, 2)
    exact = step(base, b, 1)
    naive = plan((a, b), frozenset([0]), layout((a, b), 1))
    return not naive.replay and all(old[r].w != exact[r].w for r in b)
