"""Two distinct panel actions. The receiver runs from one pinned input."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from dataclasses import replace
from tempfile import TemporaryDirectory
from typing import Any

from erasemap.pair_archive import Ring
from erasemap.pair_data import Dataset, custom, public
from erasemap.reader_packet import MAX_PACKET, SCHEMA, Request, pin, publish, request
from erasemap.reader_plan import frontier, select

FIELDS = ("dataset", "csv", "drop", "lost", "blocked", "protect", "cap")
OPEN = ("packet", "digest")


def _group(ids: Ring, field: str) -> Ring:
    group = tuple(i for i, k in enumerate(ids) if str(k) in field.split(","))
    if ",".join(str(ids[i]) for i in group) != field:
        raise ValueError("Invalid selection")
    return group


def query(data: Dataset, fields: dict[str, str]) -> Request:
    return request(
        data,
        _group(data.ids, fields["drop"]),
        _group(tuple(range(1, 9)), fields["lost"]),
        _group(data.ids, fields["blocked"]),
        fields["protect"] == "1",
        int(fields["cap"]),
    )


def preview(data: Dataset, fields: dict[str, str], *, emit: bool = True) -> dict[str, Any]:
    q = query(data, fields)
    options = q.options()
    fast = select(options, 8)
    chosen = select(options, q.cap)
    unrestricted = replace(q, protect=False, cap=8)
    other = unrestricted.options()
    ordinary = frontier(q.order, q.counts, q.drop, q.lost, q.blocked, matching=True)
    if not other:
        status = "UNAVAILABLE"
    elif not options:
        status = "BLOCKED"
    elif not chosen:
        status = "LIMIT"
    else:
        status = "READY"
    loose = replace(q, cap=8)
    result: dict[str, Any] = dict(
        status=status,
        excluded=q.names(q.drop),
        blocked=q.names(q.blocked),
        protect=q.protect,
        cap=q.cap,
        lost=[i + 1 for i in q.lost],
        fast=loose.explain(fast) if fast else None,
        least=loose.explain(options[0]) if options else None,
        matching=bool(ordinary),
        possible=[list(c.point) for c in options],
        plan=q.explain(chosen) if chosen else None,
        minimum=len(options[0].exposed) if options else None,
        retained=sum(v for i, v in enumerate(q.counts) if i not in q.drop),
        order=q.names(q.order),
    )
    if chosen and emit:
        data_bytes = publish(q, data)
        result.update(packet=data_bytes.decode("ascii"), digest=pin(data_bytes))
    return result


def load(fields: dict[str, str]) -> Dataset:
    if (
        set(fields) != set(FIELDS)
        or fields["protect"] not in ("0", "1")
        or fields["cap"] not in tuple(map(str, range(9)))
        or any(len(v) > 48 for k, v in fields.items() if k != "csv")
        or (fields["dataset"] == "csv") != bool(fields["csv"])
    ):
        raise ValueError("Bad preparation request")
    return custom(fields["csv"]) if fields["csv"] else public(fields["dataset"])


def prepare(fields: dict[str, str]) -> dict[str, Any]:
    return preview(load(fields), fields)


def receive(fields: dict[str, str]) -> dict[str, Any]:
    if set(fields) != set(OPEN):
        raise ValueError("Invalid request")
    digest = fields["digest"]
    raw = fields["packet"].encode("ascii")
    if (
        not 0 < len(raw) <= MAX_PACKET
        or not re.fullmatch("[0-9a-f]{64}", digest)
        or pin(raw) != digest
    ):
        raise ValueError("Pin mismatch")
    with TemporaryDirectory(prefix="erasemap-reader-") as work:
        child = subprocess.run(
            [sys.executable, "-IB", "-m", "erasemap.reader_worker", digest],
            input=raw,
            timeout=20,
            capture_output=True,
            check=False,
            cwd=work,
        )
    if child.returncode != 0:
        raise ValueError("Cannot verify input")
    result = json.loads(child.stdout)
    if (
        not isinstance(result, dict)
        or result.get("schema") != SCHEMA
        or result.get("pin") != digest
    ):
        raise ValueError("Wrong output")
    return result
