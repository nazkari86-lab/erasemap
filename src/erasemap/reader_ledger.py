"""Local, per-recipient audit of downloaded recovery packets. No packet storage."""

from __future__ import annotations

import json
import os
import re
import secrets
import sqlite3
import unicodedata
from contextlib import closing
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

from erasemap import reader_panel
from erasemap.proof_bundle import canonical_json
from erasemap.reader_packet import Request, parse, pin, publish, read_packet
from erasemap.reader_pool import History, decide
from erasemap.reader_total import (
    decide_total,
    decode_total,
    encode_total,
    from_allowed,
    retained,
    verify_local,
)
from erasemap.total_span import survivors

PREVIEW = (*reader_panel.FIELDS, "recipient")
ISSUE = (*PREVIEW, "revision")
IMPORT = ("dataset", "csv", "recipient", "packet", "digest")
SAMPLE = ("case",)


class Changed(ValueError):
    """Preview is stale or belongs to another training table."""


class LedgerError(ValueError):
    """Do not issue if the previous release cannot be reconstructed."""


def recipient_key(value: str) -> str:
    word = unicodedata.normalize("NFKC", value).strip().casefold()
    if not re.fullmatch(r"[a-z\u0430-\u044f\u04510-9][a-z\u0430-\u044f\u04510-9_-]{0,39}", word):
        raise ValueError("Invalid recipient alias")
    return pin(word.encode())


def _decode(body: str, digest: str) -> History:
    if pin(body.encode()) != digest:
        raise LedgerError("Damaged ledger")
    item = json.loads(body)
    fields = ("raw", "files", "drop", "blocked", "protected")
    if not isinstance(item, dict):
        raise LedgerError("Unknown schema")
    # Old dev38 entries lack totals. Once a total is recorded the old reader
    # rejects the expanded schema instead of silently forgetting that observation.
    totals = item.pop("totals", [])
    if not isinstance(totals, list) or len(totals) > 92:
        raise LedgerError("Bad previous totals")
    for group in totals:
        if (
            not isinstance(group, list)
            or not 5 <= len(group) <= 7
            or any(type(i) is not int or i not in range(8) for i in group)
            or sorted(set(group)) != group
        ):
            raise LedgerError("Bad prior total")
    if set(item) != {*fields, "cap"}:
        raise LedgerError("Unknown schema")
    for k in fields:
        indexes = item[k]
        if (
            not isinstance(indexes, list)
            or any(type(i) is not int or i not in range(8) for i in indexes)
            or sorted(set(indexes)) != indexes
        ):
            raise LedgerError("Bad index list")
        item[k] = tuple(indexes)
    h = History(**item, totals=tuple(tuple(g) for g in totals))
    if (
        type(h.cap) is not int
        or h.cap not in range(9)
        or tuple(sorted(set(h.totals))) != h.totals
        or any(not set(survivors(h.drop)).issubset(g) for g in h.totals)
        or not h.drop
        or not set(h.drop) <= set(h.protected)
    ):
        raise LedgerError("Bad prior policy")
    return h


def _summary(q: Request, prior: History, sequence: int) -> dict[str, Any]:
    return dict(
        count=sequence,
        total_groups=len(prior.totals),
        excluded=q.names(prior.drop),
        protected=q.names(prior.protected),
        exposed=q.names(prior.seen(q.order)),
        limit=prior.cap,
        raw=q.names(prior.raw),
        files=[i + 1 for i in prior.files],
    )


def demonstration(case: str) -> dict[str, Any]:
    """An immutable illustration. No file output and no interaction with the ledger."""
    if case not in ("lost", "delete", "stopped"):
        raise ValueError("Unknown illustration")
    base = dict(dataset="mhealth", csv="", drop="8", blocked="", protect="1", lost="6", cap="1")
    data = reader_panel.load(base)
    first = reader_panel.query(data, base)
    prior = History().add(first, first.selected())
    q = reader_panel.query(
        data,
        dict(base, drop="2,8" if case == "delete" else "8", lost="1" if case == "stopped" else "8"),
    )
    d = decide(q, prior)
    return dict(
        case=case,
        status=d.status,
        before=q.names(d.before),
        naive=q.names(d.naive),
        after=q.names(d.after),
        cost=d.choice.cost if d.choice else None,
        original=d.alone.cost if d.alone else None,
        first=first.explain(first.selected()),
        excluded=q.names(q.drop),
        lost=q.lost[0] + 1,
    )


class Ledger:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or Path.home() / ".erasemap" / "releases-v1.sqlite3"
        self.marker = self.path.with_name(self.path.name + ".id")
        self.initialized = self.path.exists() or self.marker.exists()

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if (
            self.path.is_symlink()
            or self.marker.is_symlink()
            or (self.initialized and not self.path.exists())
            or self.marker.exists() != self.path.exists()
        ):
            raise LedgerError("Not a regular file")
        new = False
        try:
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            if not self.path.is_file() or self.path.stat().st_size == 0:
                raise LedgerError("Invalid store") from None
        else:
            os.close(fd)
            new = True
        db = sqlite3.connect(self.path, timeout=4)
        try:
            db.execute("BEGIN IMMEDIATE")
            if not new and db.execute("PRAGMA user_version").fetchone() != (38,):
                raise LedgerError("Wrong file")
            if new:
                fingerprint = secrets.randbelow(2**31 - 1) + 1
                with self.marker.open("xb") as f:
                    f.write(str(fingerprint).encode("ascii"))
                    f.flush()
                    os.fsync(f.fileno())
                db.execute(f"PRAGMA application_id={fingerprint}")
                db.execute("PRAGMA user_version=38")
                db.execute(
                    "CREATE TABLE releases (scope TEXT NOT NULL, "
                    "num INTEGER NOT NULL, source TEXT NOT NULL, state TEXT NOT NULL, "
                    "digest TEXT NOT NULL, packet TEXT NOT NULL, imported INTEGER NOT NULL, "
                    "PRIMARY KEY(scope,num), UNIQUE(scope,packet))"
                )
                db.execute("CREATE TABLE sources (series TEXT PRIMARY KEY, source TEXT NOT NULL)")
                db.commit()
                db.execute("BEGIN IMMEDIATE")
            current = db.execute("PRAGMA application_id").fetchone()[0]
            with self.marker.open("rb") as f:
                if current <= 0 or f.read(32) != str(current).encode("ascii"):
                    raise LedgerError("Unrecognized history")
            self.initialized = True
        except BaseException:
            db.close()
            raise
        return db

    def handle(self, action: str, fields: dict[str, str]) -> dict[str, Any]:
        if action == "example":
            return demonstration(fields["case"])
        aggregate = action.startswith("total-")
        if aggregate:
            action = action.removeprefix("total-")
        if action not in ("prepare", "issue", "import", "local") or (
            aggregate and action == "import"
        ):
            raise ValueError("Unexpected action")
        args = fields.copy()
        recipient = recipient_key(args.pop("recipient"))
        revision = args.pop("revision", "")
        importing = action == "import"
        if importing:
            previous = args.pop("packet").encode("ascii")
            digest = args.pop("digest")
            args.update(drop="1", lost="", blocked="", cap="1", protect="1")
        data = reader_panel.load(args)
        series = pin(canonical_json([recipient, args["dataset"]]))
        source = pin(
            canonical_json([data.ids, [sorted(rows) for rows in data.train], data.classes])
        )
        scope = pin(canonical_json([recipient, source]))
        q = reader_panel.query(data, args)
        if importing:
            received = read_packet(previous, digest)
            if received.get("mode") == "total":
                obj, _ = decode_total(previous, digest)
                q = replace(
                    q,
                    drop=tuple(obj["drop"]),
                    blocked=tuple(obj["blocked"]),
                    cap=obj["cap"],
                    protect=obj["protect"],
                )
                if encode_total(q, retained(data, q.drop)) != previous:
                    raise Changed("Wrong source")
                c = None
            else:
                q, c, _ = parse(previous, digest)
                if (
                    q.order != reader_panel.query(data, args).order
                    or publish(q, data, c) != previous
                ):
                    raise Changed("Wrong source")
        with closing(self._connect()) as db, db:
            record = db.execute("SELECT source FROM sources WHERE series=?", (series,)).fetchone()
            if record and record != (source,):
                raise Changed("Source changed")
            last = db.execute(
                "SELECT num,source,state,digest FROM releases WHERE scope=? "
                "ORDER BY num DESC LIMIT 1",
                (scope,),
            ).fetchone()
            prior = History()
            sequence = 0
            if record and not last:
                raise LedgerError("Missing history")
            if last:
                sequence, saved, body, checksum = last
                if source != saved:
                    raise Changed("Different data in existing series")
                prior = _decode(body, checksum)
            if importing:
                db.execute("INSERT OR IGNORE INTO sources VALUES(?,?)", (series, source))
                seen = db.execute(
                    "SELECT 1 FROM releases WHERE scope=? AND packet=?", (scope, digest)
                ).fetchone()
                if not seen:
                    prior = prior.add_total(q) if c is None else prior.add(q, c)
                    self._insert(db, scope, sequence, source, prior, digest, True)
                    sequence += 1
                return dict(
                    history=_summary(q, prior, sequence),
                    duplicate=bool(seen),
                    violation=bool(
                        set(prior.protected).intersection(prior.seen(q.order))
                        or len(prior.seen(q.order)) > prior.cap
                    ),
                )

            def token(index: int, h: History) -> str:
                return pin(canonical_json([aggregate, scope, source, asdict(q), index, asdict(h)]))

            stamp = token(sequence, prior)
            if action != "prepare" and stamp != revision:
                raise Changed("Recalculate before issuing")
            d = decide(q, prior)
            total = decide_total(q, prior)
            if action == "prepare":
                report = reader_panel.preview(data, args, emit=False)
                if sequence:
                    report.update(
                        status=d.status,
                        minimum=d.minimum,
                        fast=None,
                        least=None,
                        possible=[],
                        plan=q.explain(d.choice) if d.choice else None,
                    )
                report.update(
                    mode="total" if aggregate else "parts",
                    history=_summary(q, prior, sequence),
                    limit=d.limit,
                    pooled=q.names(d.after),
                    naive=q.names(d.naive),
                    standalone=q.explain(d.alone) if d.alone else None,
                    adjusted=d.choice != d.alone,
                    revision=stamp,
                    comparison={
                        "parts": dict(
                            status=d.status,
                            read=d.choice.cost if d.choice else None,
                            exposed=q.names(d.after) if d.choice else None,
                        ),
                        "total": dict(
                            status=total.status,
                            read=0 if total.status == "READY" else None,
                            exposed=q.names(total.exposed),
                        ),
                    },
                )
                if aggregate:
                    local = total.local
                    plan = None
                    if total.status == "READY" and local is not None:
                        plan = dict(
                            read=0,
                            raw=[],
                            files=[],
                            exposed=[],
                            pairs=[],
                            subtract=[],
                            local_rows=local.cost,
                            local_pairs=len(local.files),
                        )
                    report.update(
                        status=total.status,
                        plan=plan,
                        fast=None,
                        least=None,
                        minimum=len(total.exposed),
                        pooled=q.names(total.exposed),
                        adjusted=False,
                        possible=[],
                    )
                return report
            if aggregate:
                if total.status != "READY" or total.local is None:
                    raise Changed("No aggregate")
                packet = encode_total(q, from_allowed(q, data, total.local))
                updated = prior.add_total(q)
            else:
                if not d.choice:
                    raise Changed("No plan")
                packet = publish(q, data, d.choice)
                updated = prior.add(q, d.choice)
            digest = pin(packet)
            if action == "local":
                answer = reader_panel.receive(dict(packet=packet.decode("ascii"), digest=digest))
                if aggregate:
                    answer["refit"] = verify_local(data, q, packet, answer)
                return answer
            read_packet(packet, digest)
            db.execute("INSERT OR IGNORE INTO sources VALUES(?,?)", (series, source))
            known = db.execute(
                "SELECT 1 FROM releases WHERE scope=? AND packet=?", (scope, digest)
            ).fetchone()
            if not known:
                self._insert(db, scope, sequence, source, updated, digest, False)
                sequence += 1
            return dict(
                packet=packet.decode("ascii"),
                digest=digest,
                history=_summary(q, updated, sequence),
                revision=token(sequence, updated),
                duplicate=bool(known),
            )

    @staticmethod
    def _insert(
        db: sqlite3.Connection,
        scope: str,
        num: int,
        source: str,
        h: History,
        digest: str,
        imported: bool,
    ) -> None:
        state = asdict(h)
        if not h.totals:
            state.pop("totals")
        body = canonical_json(state)
        db.execute(
            "INSERT INTO releases VALUES(?,?,?,?,?,?,?)",
            (scope, num + 1, source, body.decode(), pin(body), digest, int(imported)),
        )
