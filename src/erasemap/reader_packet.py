"""A minimal, offline, single-request release for a separate recovery process.

The publisher is trusted to bind the right data and revocation list. A receiver
needs its SHA-256 pin out of band. There is no target digest or reference fit.
"""

from __future__ import annotations

import json
from base64 import b64decode, b64encode
from dataclasses import asdict, dataclass
from hashlib import sha256
from struct import Struct
from typing import Any

from erasemap.cohort_head import fit
from erasemap.pair_archive import DELETIONS, Ring, edges, placement
from erasemap.pair_data import Dataset
from erasemap.pair_replay import pack
from erasemap.proof_bundle import canonical_json
from erasemap.reader_plan import Choice, check, frontier, select
from erasemap.ridge_state import Rows, Statistics

SCHEMA = "erasemap.reader.v1"
EXPLICIT = "erasemap.reader.v2"
MAX_PACKET = 800_000


def pin(raw: bytes) -> str:
    return sha256(raw).hexdigest()


@dataclass(frozen=True)
class Request:
    ids: Ring
    counts: Ring
    order: Ring
    drop: Ring
    lost: Ring
    blocked: Ring
    protect: bool
    cap: int
    dimensions: int
    classes: int

    def options(self) -> tuple[Choice, ...]:
        if (
            any(type(i) is not int for i in (self.dimensions, self.classes, self.cap))
            or not 1 <= self.dimensions <= 32
            or not 2 <= self.classes <= 16
            or not 0 <= self.cap <= 8
            or type(self.protect) is not bool
            or len(self.ids) != 8
            or len(self.counts) != 8
            or any(type(v) is not int or not 1 <= v <= 6000 for v in self.counts)
            or sum(self.counts) > 6000
            or any(type(v) is not int or v not in range(1, 100) for v in self.ids)
            or tuple(sorted(set(self.ids))) != self.ids
            or self.drop not in DELETIONS
            or len(self.lost) > 8
            or len(self.blocked) > 8
        ):
            raise ValueError("Bad request")
        return frontier(
            self.order, self.counts, self.drop, self.lost, self.blocked, protect=self.protect
        )

    def tilings(self) -> tuple[Choice, ...]:
        self.options()  # Validate the request before any enumeration.
        return frontier(
            self.order,
            self.counts,
            self.drop,
            self.lost,
            self.blocked,
            protect=self.protect,
            exhaustive=True,
        )

    def validate(self, c: Choice) -> None:
        check(
            c, self.order, self.counts, self.drop, self.lost, self.blocked, self.protect, self.cap
        )

    def selected(self) -> Choice:
        chosen = select(self.options(), self.cap)
        if chosen is None:
            raise ValueError("Infeasible request")
        self.validate(chosen)
        return chosen

    def names(self, indexes: Ring) -> list[int]:
        return [self.ids[i] for i in indexes]

    def explain(self, c: Choice) -> dict[str, object]:
        self.validate(c)
        return dict(
            exposed=self.names(c.exposed),
            read=c.cost,
            raw=self.names(tuple(i for i, _ in c.raw)),
            subtract=self.names(tuple(i for i, v in c.raw if v == -1)),
            pairs=[self.names(edges(self.order)[i]) for i in c.files],
            files=[i + 1 for i in c.files],
        )


def request(
    data: Dataset, drop: Ring, lost: Ring, blocked: Ring, protect: bool, cap: int
) -> Request:
    return Request(
        data.ids,
        data.counts,
        placement(data.counts),
        drop,
        lost,
        blocked,
        protect,
        cap,
        len(data.test[0]) - 1,
        data.classes,
    )


def training_rows(rows: Rows, d: int) -> bytes:
    fmt = Struct(f">B{d}h")
    return b"".join(fmt.pack(*row) for row in rows)


def _decode(blob: str, size: int) -> bytes:
    if type(blob) is not str or len(blob) != 4 * ((size + 2) // 3):
        raise ValueError("Size mismatch")
    data = b64decode(blob, validate=True)
    if len(data) != size or b64encode(data).decode() != blob:
        raise ValueError("Malformed payload")
    return data


def _key(prefix: str, i: int) -> str:
    return f"{prefix}-{i}"


def publish(req: Request, data: Dataset, choice: Choice | None = None) -> bytes:
    """Trusted source step, before transfer. Never send any extra payloads."""
    c = req.selected() if choice is None else choice
    if (
        req.ids != data.ids
        or req.counts != data.counts
        or req.dimensions != len(data.test[0]) - 1
        or req.classes != data.classes
    ):
        raise ValueError("Dataset changed")
    _, pairs = pack(data, edges(req.order), "")
    return issue(req, c, pairs, tuple(training_rows(r, req.dimensions) for r in data.train))


def issue(req: Request, c: Choice, pairs: tuple[bytes, ...], rows: tuple[bytes, ...]) -> bytes:
    req.validate(c)
    pieces = {_key("pair", i): b64encode(pairs[i]).decode() for i in c.files}
    pieces.update({_key("raw", i): b64encode(rows[i]).decode() for i, _ in c.raw})
    schema = SCHEMA
    if c != req.selected():
        if c not in req.tilings():
            raise ValueError("Unknown tiling")
        schema = EXPLICIT
    body = canonical_json(dict(schema=schema, request=asdict(req), payload=pieces))
    if len(body) > MAX_PACKET:
        raise ValueError("Packet too large")
    return body


def parse(raw: bytes, expected_pin: str) -> tuple[Request, Choice, dict[str, str]]:
    if not 0 < len(raw) <= MAX_PACKET or pin(raw) != expected_pin:
        raise ValueError("Wrong packet digest")
    body = json.loads(raw.decode("ascii"))
    if (
        type(body) is not dict
        or body.keys() != {"schema", "request", "payload"}
        or body["schema"] not in (SCHEMA, EXPLICIT)
        or canonical_json(body) != raw
    ):
        raise ValueError("Malformed envelope")
    fields = body["request"]
    if type(fields) is not dict or fields.keys() != Request.__dataclass_fields__.keys():
        raise ValueError("Bad request fields")
    for name in ("order", "counts", "ids", "drop", "lost", "blocked"):
        if type(fields[name]) is not list or len(fields[name]) > 8:
            raise ValueError("Bad list")
        fields[name] = tuple(fields[name])
    req = Request(**fields)
    pieces = body["payload"]
    if type(pieces) is not dict or len(pieces) > 16:
        raise ValueError("Invalid packet")
    c = req.selected()
    if body["schema"] == EXPLICIT:
        # Payload keys identify a unique standalone tiling. No prior inputs travel.
        (alternative,) = (
            t
            for t in req.tilings()
            if {_key("pair", i) for i in t.files} | {_key("raw", i) for i, _ in t.raw}
            == pieces.keys()
        )
        if alternative == c:
            raise ValueError("Unexpected alternate format")
        req.validate(alternative)
        c = alternative
    keys = {_key("pair", i) for i in c.files} | {_key("raw", i) for i, _ in c.raw}
    if pieces.keys() != keys:
        raise ValueError("Unexpected file list")
    return req, c, pieces


def rebuild(req: Request, c: Choice, pieces: dict[str, str]) -> Statistics:
    """Only read approved payloads. No training table, lookup or oracle."""
    req.validate(c)
    d, k = req.dimensions, req.classes
    fmt = Struct(f">{d + 1 + k}q")
    row = Struct(f">B{d}h")
    matrix = [[0] * (d + 1 + k) for _ in range(d + 1)]

    def add(block: Statistics, sign: int, size: int) -> None:
        if block.count != size or block.values[0][0] != size * 10000**2:
            raise ValueError("Population mismatch")
        for i, values in enumerate(block.values):
            for j, x in enumerate(values):
                if abs(x) > size * 10000**2:
                    raise ValueError("Out-of-range summary")
                matrix[i][j] += sign * x

    for slot in c.files:
        blob = _decode(pieces[_key("pair", slot)], fmt.size * (d + 1))
        a, b = edges(req.order)[slot]
        add(Statistics(tuple(fmt.iter_unpack(blob))), 1, req.counts[a] + req.counts[b])
    for i, sign in c.raw:
        blob = _decode(pieces[_key("raw", i)], row.size * req.counts[i])
        add(Statistics.from_rows(tuple(row.iter_unpack(blob)), d, k), sign, req.counts[i])
    result = Statistics(tuple(tuple(r) for r in matrix))
    if result.count != sum(n for i, n in enumerate(req.counts) if i not in req.drop):
        raise ValueError("Unexpected size")
    return result


def read_packet(raw: bytes, expected_pin: str) -> dict[str, Any]:
    try:
        if 0 < len(raw) <= MAX_PACKET and pin(raw) == expected_pin:
            # Canonical component envelopes always start with "payload".
            if raw.startswith(b'{"blocked":'):
                from erasemap.reader_total import receive_total

                return receive_total(raw, expected_pin)
        req, c, pieces = parse(raw, expected_pin)
        state = rebuild(req, c, pieces)
        head = fit(state)
    except (ArithmeticError, TypeError, ValueError, KeyError, RecursionError) as e:
        raise ValueError("Invalid packet or receipt") from e
    return dict(
        schema=SCHEMA,
        pin=expected_pin,
        excluded=req.names(req.drop),
        blocked=req.names(req.blocked),
        protect=req.protect,
        cap=req.cap,
        retained=state.count,
        plan=req.explain(c),
        state=state.digest,
        model=dict(format="ridge-standardized-v1", input_scale=10000, **asdict(head)),
    )
