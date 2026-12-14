"""One sufficient-statistic block, computed by the trusted table owner.

The receiver gets no individual block, pair, block length or reference digest.
This does not authenticate the owner's choices. The supplied pin is out of band.
"""

from __future__ import annotations

import json
from base64 import b64encode
from dataclasses import asdict, dataclass, replace
from functools import lru_cache
from struct import Struct
from typing import Any

from erasemap.cohort_head import fit
from erasemap.pair_archive import DELETIONS, Ring, edges
from erasemap.pair_data import Dataset
from erasemap.proof_bundle import canonical_json
from erasemap.reader_packet import MAX_PACKET, SCHEMA, Request, _decode, pin, rebuild, training_rows
from erasemap.reader_plan import Choice, select
from erasemap.reader_pool import History, union
from erasemap.ridge_state import SCALE, Statistics

TOTAL = "erasemap.total.v1"


@dataclass(frozen=True)
class TotalDecision:
    status: str
    before: Ring
    exposed: Ring
    limit: int
    local: Choice | None


@lru_cache(maxsize=4096)
def local_plan(q: Request) -> Choice | None:
    """Restrictions on the output do not cap calculations inside the trusted sender."""
    return select(replace(q, cap=8, protect=False).options(), 8)


def decide_total(q: Request, prior: History, *, full: bool = False) -> TotalDecision:
    updated = prior.add_total(q)
    before, after = prior.seen(q.order), updated.seen(q.order)
    protected = set(updated.protected)
    cap = updated.cap
    unavailable = tuple(i for i in union(prior.blocked, q.blocked) if i not in q.drop)
    local = None if full else local_plan(replace(q, blocked=unavailable))
    if not set(prior.drop).issubset(q.drop):
        status = "REINSTATE"
    elif protected.intersection(before) or len(before) > cap:
        status = "ALREADY"
    elif prior.difference(q):
        status = "DIFFERENCE"
    elif protected.intersection(after):
        status = "PROTECTED"
    elif len(after) > cap:
        status = "LIMIT"
    elif not full and local is None:
        status = "UNAVAILABLE"
    else:
        status = "READY"
    return TotalDecision(status, before, after, cap, local)


def _encode(block: Statistics) -> str:
    fmt = Struct(f">{len(block.values[0])}q")
    return b64encode(b"".join(fmt.pack(*r) for r in block.values)).decode("ascii")


def from_allowed(q: Request, data: Dataset, c: Choice) -> Statistics:
    """Simulate selected files from a complete table. Do not materialize excluded blocks."""
    local = replace(q, cap=8, protect=False)
    local.validate(c)
    pairs = edges(q.order)
    blobs: dict[str, str] = {}
    for j in c.files:
        left, right = pairs[j]
        a, b = data.train[left], data.train[right]
        blobs[f"pair-{j}"] = _encode(data.block(a).combine(data.block(b)))
    for i, _ in c.raw:
        blobs[f"raw-{i}"] = b64encode(training_rows(data.train[i], q.dimensions)).decode("ascii")
    return rebuild(local, c, blobs)


def retained(data: Dataset, drop: Ring) -> Statistics:
    return data.block(
        tuple(row for i, rows in enumerate(data.train) if i not in drop for row in rows)
    )


def encode_total(q: Request, state: Statistics) -> bytes:
    size = sum(v for i, v in enumerate(q.counts) if i not in q.drop)
    if state.count != size:
        raise ValueError("Wrong population")
    return canonical_json(
        dict(
            schema=TOTAL,
            ids=q.ids,
            drop=q.drop,
            blocked=q.blocked,
            cap=q.cap,
            protect=q.protect,
            dimensions=q.dimensions,
            classes=q.classes,
            total=_encode(state),
        )
    )


def _indexes(seq: Any) -> Ring:
    if (
        not isinstance(seq, list)
        or len(seq) > 8
        or any(type(i) is not int or i not in range(8) for i in seq)
        or sorted(set(seq)) != seq
    ):
        raise ValueError("Bad index list")
    return tuple(seq)


def decode_total(raw: bytes, digest: str) -> tuple[dict[str, Any], Statistics]:
    if not 0 < len(raw) <= MAX_PACKET or pin(raw) != digest:
        raise ValueError("Invalid total pin")
    obj = json.loads(raw.decode("ascii"))
    keys = {"schema", "ids", "drop", "blocked", "cap", "protect", "dimensions", "classes", "total"}
    if (
        type(obj) is not dict
        or obj.keys() != keys
        or obj["schema"] != TOTAL
        or canonical_json(obj) != raw
    ):
        raise ValueError("Bad total envelope")
    drop, block = _indexes(obj["drop"]), _indexes(obj["blocked"])
    ids, d, k = obj["ids"], obj["dimensions"], obj["classes"]
    if (
        not isinstance(ids, list)
        or len(ids) != 8
        or any(type(i) is not int or not 1 <= i <= 99 for i in ids)
        or sorted(set(ids)) != ids
        or drop not in DELETIONS
        or set(drop).intersection(block)
        or type(obj["cap"]) is not int
        or obj["cap"] not in range(9)
        or type(obj["protect"]) is not bool
        or type(d) is not int
        or not 1 <= d <= 32
        or type(k) is not int
        or not 2 <= k <= 16
        or type(obj["total"]) is not str
    ):
        raise ValueError("Bad total metadata")
    fmt = Struct(f">{d + 1 + k}q")
    blob = _decode(obj["total"], (d + 1) * fmt.size)
    state = Statistics(tuple(fmt.iter_unpack(blob)))
    n = state.count
    if (
        not 8 - len(drop) <= n <= 6000 - len(drop)
        or state.values[0][0] != n * SCALE**2
        or any(abs(x) > n * SCALE**2 for r in state.values for x in r)
    ):
        raise ValueError("Bad total size")
    return obj, state


def receive_total(raw: bytes, digest: str) -> dict[str, Any]:
    obj, state = decode_total(raw, digest)
    ids = obj["ids"]
    return dict(
        schema=SCHEMA,
        mode="total",
        pin=digest,
        state=state.digest,
        excluded=[ids[i] for i in obj["drop"]],
        blocked=[ids[i] for i in obj["blocked"]],
        protect=obj["protect"],
        cap=obj["cap"],
        retained=state.count,
        plan=dict(read=0, raw=[], files=[], exposed=[], pairs=[], subtract=[]),
        model=dict(format="ridge-standardized-v1", input_scale=SCALE, **asdict(fit(state))),
    )


def verify_local(
    data: Dataset, q: Request, packet: bytes, answer: dict[str, Any]
) -> dict[str, int]:
    """Compare the worker output to retained rows and a deterministic continuation."""
    _, state = decode_total(packet, pin(packet))
    keep = tuple(row for i, rows in enumerate(data.train) if i not in q.drop for row in rows)
    expected = data.block(keep)
    head = fit(expected)
    if (
        state != expected
        or answer["state"] != expected.digest
        or answer["excluded"] != q.names(q.drop)
        or any(
            canonical_json(answer["model"][k]) != canonical_json(v) for k, v in asdict(head).items()
        )
    ):
        raise ValueError("Refit mismatch")
    extra = data.test[:12]
    updated = state.combine(data.block(extra))
    reference = data.block(keep + extra)
    if updated != reference or fit(updated) != fit(reference):
        raise ValueError("Continuation mismatch")
    return dict(retained=expected.count, extra=len(extra), bytes=len(packet))
