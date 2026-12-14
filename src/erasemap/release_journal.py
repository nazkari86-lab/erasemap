"""A local trusted publishing boundary for the two fixed, deterministic stream fixtures.

The caller must keep the latest Anchor outside both the journal and the archive.
A restored database is never a source of the current anchor or signing key.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from erasemap.neural_replay import Ensemble
from erasemap.neural_state import SEEDS, SHARDS, classify
from erasemap.proof_bundle import canonical_json
from erasemap.resilient_replay import FORMAT, PARITY, Result, encode
from erasemap.stream_archive import Snapshot, Unverified
from erasemap.stream_data import ROUNDS, Route, Routes, Stream

DOMAIN = "erasemap.releases.v1"
POLICY = "planned_xor"


@dataclass(frozen=True)
class Anchor:
    public: bytes
    tip: str


@dataclass(frozen=True)
class Release:
    turn: int
    deleted: tuple[int, ...]
    archive: str
    model: str


def batches(data: Stream, deleted: tuple[int, ...]) -> Route:
    return tuple(
        b for t in range(len(deleted) + 1) for b in data.arrivals(t) if b[0] not in deleted
    )


def fingerprint(state: Ensemble) -> str:
    if len(state) != SHARDS:
        raise Unverified("Incomplete ensemble")
    return sha256(b"".join(encode(m) for m in state)).hexdigest()


@dataclass(frozen=True)
class History:
    data: Stream
    seed: int
    anchor: Anchor
    chain: tuple[Release, ...]

    @property
    def current(self) -> Release:
        return self.chain[-1]

    @property
    def routes(self) -> Routes:
        return self.data.routes(batches(self.data, self.current.deleted))

    def check(self, model: Ensemble, generation: int) -> None:
        if (type(generation) is not int or generation != self.current.turn
                or fingerprint(model) != self.current.model):
            raise Unverified("Wrong generation or different model and optimizer")

    def inventory(self, snap: Snapshot, turn: int) -> dict[tuple[int, int], tuple[str, str]]:
        if type(turn) is not int or not 0 <= turn <= self.current.turn:
            raise Unverified("Unknown generation")
        release = self.chain[turn]
        previous = self.chain[turn - 1].archive if turn else ""
        meta = snap.verify(Ed25519PublicKey.from_public_bytes(self.anchor.public), release.archive)
        if (
            meta.get("data") != self.data.digest or meta.get("seed") != self.seed
            or meta.get("deleted") != list(release.deleted) or meta.get("previous") != previous
            or meta.get("codec") != FORMAT or meta.get("turn") != turn
            or meta.get("policy") != POLICY
        ):
            raise Unverified("Unexpected archive context")
        return {(s, k): (tag, digest) for s, k, tag, digest in meta["inventory"]}


@dataclass(frozen=True)
class Journal:
    path: Path
    data: Stream
    seed: int

    def initialize(self, key: Ed25519PublicKey) -> Anchor:
        """Bootstrap explicitly on a new file only. Never resets an existing history."""
        if type(self.seed) is not int or self.seed not in SEEDS:
            raise ValueError("Unknown seed")
        self.path.touch(exist_ok=False, mode=0o600)
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("CREATE TABLE releases (turn INTEGER PRIMARY KEY, receipt BLOB NOT NULL)")
        return Anchor(key.public_bytes_raw(), "")

    def _encode(self, anchor: Anchor, row: Release) -> bytes:
        return canonical_json([
            DOMAIN, anchor.public.hex(), self.data.digest, self.seed, anchor.tip,
            row.turn, row.deleted, row.archive, row.model,
        ])

    @contextmanager
    def _open(self, write: bool) -> Iterator[sqlite3.Connection]:
        uri = self.path.resolve().as_uri() + ("?mode=rw" if write else "?mode=ro")
        try:
            with closing(sqlite3.connect(uri, uri=True, timeout=2)) as db, db:
                db.execute("PRAGMA trusted_schema=OFF")
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db
        except (sqlite3.Error, OSError) as error:
            raise Unverified("Release journal unavailable") from error

    def _read(self, db: sqlite3.Connection, anchor: Anchor) -> History:
        cursor = Anchor(anchor.public, "")
        rows: list[Release] = []
        for t, (index, raw) in enumerate(db.execute(
            "SELECT turn, receipt FROM releases ORDER BY turn LIMIT ?", (ROUNDS + 2,)
        )):
            if index != t or t > ROUNDS or type(raw) is not bytes or len(raw) > 2048:
                raise Unverified("Unexpected release row")
            try:
                obj = json.loads(raw)
                row = Release(t, tuple(obj[6]), obj[7], obj[8])
                if self._encode(cursor, row) != raw:
                    raise Unverified("Unexpected chain or run context")
            except (KeyError, ValueError, IndexError, TypeError, RecursionError) as error:
                raise Unverified("Invalid release history") from error
            rows.append(row)
            cursor = Anchor(cursor.public, sha256(raw).hexdigest())
        if cursor != anchor:
            raise Unverified("Stale or incomplete journal")
        return History(self.data, self.seed, cursor, tuple(rows))

    def read(self, anchor: Anchor) -> History:
        with self._open(False) as db:
            history = self._read(db, anchor)
        if not history.chain:
            raise Unverified("No release available")
        return history

    def publish(self, anchor: Anchor, result: Result, owner: int | None = None) -> Anchor:
        """Trusted trainer only. Caller persists the returned anchor separately."""
        with self._open(True) as db:
            past = self._read(db, anchor)
            turn = len(past.chain)
            if turn == 0 and owner is None:
                removed: tuple[int, ...] = ()
            elif (0 < turn <= ROUNDS and type(owner) is int and owner in self.data.owners
                  and owner not in past.current.deleted):
                removed = (*past.current.deleted, owner)
            else:
                raise Unverified("Unexpected deletion request")
            snap = result.archive
            row = Release(turn, removed, snap.pin, fingerprint(result.state))
            next_history = History(self.data, self.seed, anchor, (*past.chain, row))
            inventory = next_history.inventory(snap, turn)
            if (result.routes != next_history.routes or PARITY not in inventory
                    or set(snap.files) != inventory.keys()
                    or any(sha256(snap.files[k]).hexdigest() != digest
                           for k, (_, digest) in inventory.items())):
                raise Unverified("Incomplete release or wrong data order")
            for i, path in enumerate(result.routes):
                if path and snap.files.get((i, len(path))) != encode(result.state[i]):
                    raise Unverified("Archive lacks final model")
            raw = self._encode(anchor, row)
            db.execute("INSERT INTO releases VALUES (?, ?)", (turn, raw))
        return Anchor(anchor.public, sha256(raw).hexdigest())

    def predict(self, anchor: Anchor, generation: int, state: Ensemble) -> tuple[int, ...]:
        """Check current state on both sides of inference. No results on an observed race."""
        self.read(anchor).check(state, generation)
        output = classify(tuple(m.predict(self.data.test) for m in state))
        self.read(anchor).check(state, generation)
        return output
