"""Fixed-query catalogue integrity under independently restored item vectors."""

from __future__ import annotations

import sqlite3
from bisect import bisect_left
from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
from struct import Struct
from typing import Any

from erasemap.basket import History, Model, Row, bank, digest, indexed, init, links, load, train

SIZE = 4096
K = 5
Vector = tuple[int, ...]
Table = tuple[Vector, ...]
Scores = tuple[int, ...]
PACK = Struct(">8h")


def minimum(clean: Scores, old: Scores, k: int) -> tuple[int | None, ...]:
    """Minimum stale rows for each ID to reach top k. Break ties by lower ID."""
    if len(clean) != len(old) or not 1 <= k <= len(clean):
        raise ValueError("Invalid ranking")
    base = sorted((-x, i) for i, x in enumerate(clean))
    # Even when everyone else is at their worst, k better rows block entry.
    gate = sorted((-min(x, old[i]), i) for i, x in enumerate(clean))[k - 1]
    result: list[int | None] = []
    for i, x in enumerate(clean):
        best = None
        if (-x, i) <= gate:
            best = max(0, bisect_left(base, (-x, i)) - k + 1)
        if old[i] > x and (-old[i], i) <= gate:
            cost = 1 + max(0, bisect_left(base, (-old[i], i)) - k + 1)
            if best is None or cost < best:
                best = cost
        result.append(best)
    return tuple(result)


def witness(clean: Scores, old: Scores, k: int, item: int) -> list[int] | None:
    """Construct the smallest rollback, preferring a fresh target in a tie."""
    cost = minimum(clean, old, k)[item]
    if cost is None:
        return None
    for flip, value in enumerate((clean[item], old[item])):
        threshold = -value, item
        higher = [i for i, x in enumerate(clean) if i != item and (-x, i) < threshold]
        need = max(0, len(higher) - k + 1)
        drops = [i for i in higher if (-old[i], i) > threshold]
        if need + flip == cost and len(drops) >= need:
            return sorted(([item] if flip else []) + drops[:need])
    raise ValueError("No witness for reachable item")


def quant(row: Row) -> Vector:
    return tuple(max(-1023, min(1023, round(x * 2048))) for x in row.w)


def catalogue(model: Model) -> Table:
    return tuple(quant(model.get(i, init(i))) for i in range(SIZE, SIZE * 2))


def fingerprint(table: Table) -> str:
    return sha256(b"".join(PACK.pack(*v) for v in table)).hexdigest()


def scores(table: Table, q: Vector) -> Scores:
    a, b, c, d, e, f, g, h = q
    return tuple(
        a * u + b * v + c * w + d * x + e * y + f * z + g * s + h * t
        for u, v, w, x, y, z, s, t in table
    )


def top(values: Scores, k: int = K) -> list[int]:
    return sorted(range(len(values)), key=lambda i: (-values[i], i))[:k]


def mix(clean: Table, old: Table, ids: list[int]) -> Table:
    rows = list(clean)
    for i in ids:
        rows[i] = old[i]
    return tuple(rows)


def sql_replay(data: History, owner: int) -> tuple[Model, int]:
    """Rebuild from retained SQL rows, then challenge a separate restored copy."""
    with (
        closing(sqlite3.connect(":memory:")) as live,
        closing(sqlite3.connect(":memory:")) as backup,
        closing(sqlite3.connect(":memory:")) as restored,
    ):
        rows = [(i, u, *data.train[i]) for i, u in enumerate(data.owners)]
        kept = [r for r in rows if r[1] != owner]
        if len(kept) == len(rows):
            raise ValueError("Owner absent")
        with live:
            live.execute("CREATE TABLE events(i INTEGER PRIMARY KEY, owner, a, b, c)")
            live.executemany("INSERT INTO events VALUES(?,?,?,?,?)", rows)
        live.backup(backup)

        def read(db: sqlite3.Connection) -> list[tuple[int, ...]]:
            return db.execute("SELECT * FROM events ORDER BY i").fetchall()

        def erase(db: sqlite3.Connection) -> None:
            with db:
                db.execute("DELETE FROM events WHERE owner=?", (owner,))
            if read(db) != kept:
                raise ValueError("Wrong retained events")

        erase(live)
        fresh = read(live)
        ref, _ = train(
            History(tuple(x[1] for x in fresh), tuple((a, b, c) for _, _, a, b, c in fresh), ()),
            frozenset(),
        )
        for event in data.train:
            for r in event:
                ref.setdefault(r, init(r))
        backup.backup(restored)
        returned = len(read(restored)) - len(fresh)
        if read(restored) != rows:
            raise ValueError("Wrong SQL snapshot")
        erase(restored)
        if read(live) != kept:
            raise ValueError("Original affected")
        return ref, returned


@dataclass(frozen=True)
class Trial:
    old: Table
    clean: Table
    query: Vector
    report: dict[str, Any]


def trial(source: str, owner: int) -> Trial:
    data = load(source)
    if type(owner) is not int:
        raise ValueError("Expected an integer")
    reference, returned = sql_replay(data, owner)
    archive = bank(source)
    patch, _, _ = indexed(data, data.remove(owner), archive, links(source))
    model = patch
    if digest(model) != digest(reference):
        raise ValueError("Wrong model")
    old, clean = catalogue(archive.current), catalogue(model)
    changed = [i for i in range(SIZE) if clean[i] != old[i]]
    contexts = list(dict.fromkeys(e[0] for u, e in data.test if u != owner))[:32]
    if len(contexts) != 32:
        raise ValueError("Missing contexts")
    cases: list[dict[str, Any]] = []
    for context in contexts:
        q = quant(model.get(context, init(context)))
        x, y = scores(clean, q), scores(old, q)
        a, b = top(x), top(y)
        endpoints = set(a + b)
        costs = minimum(x, y, K)
        extra = sorted((v, i) for i, v in enumerate(costs) if v is not None and i not in endpoints)
        target = extra[0][1] if extra else None
        stale = witness(x, y, K, target) if target is not None else changed[:1]
        if stale is None:
            raise ValueError("Missing rollback")
        partial = top(scores(mix(clean, old, stale), q))
        if target is not None and (target not in partial or len(stale) != costs[target]):
            raise ValueError("Wrong rollback")
        cases.append(
            dict(
                context=context,
                clean=a,
                old=b,
                mixed=partial,
                stale=stale,
                target=target,
                extra=len(extra),
                union=len(endpoints),
            )
        )
    case = min(
        cases,
        key=lambda c: (
            (c["target"] is None, c["clean"] == c["old"]) if c["target"] is None else (False, False)
        ),
    )
    q = quant(model.get(case["context"], init(case["context"])))
    partial_table = mix(clean, old, case["stale"])
    repaired = mix(partial_table, clean, case["stale"])
    if repaired != clean:
        raise ValueError("Repair failed")
    report = dict(
        schema="erasemap.catalog.1",
        source=source,
        owner=owner,
        model=digest(model),
        returned=returned,
        changed=len(changed),
        size=SIZE,
        old_hash=fingerprint(old),
        clean_hash=fingerprint(clean),
        mixed_hash=fingerprint(partial_table),
        repaired_hash=fingerprint(repaired),
        repaired=top(scores(repaired, q)),
        case=case,
        cases=cases,
    )
    return Trial(old, clean, q, report)
