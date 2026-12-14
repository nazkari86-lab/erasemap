"""Plan before disclosure. Exact recovery using authenticated prefixes across releases."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Any

from erasemap.neural_replay import Ensemble
from erasemap.neural_state import Network, steps
from erasemap.proof_bundle import canonical_json
from erasemap.release_journal import Anchor, History, Journal
from erasemap.resilient_replay import PACK, decode, encode
from erasemap.restricted_replay import (
    Reads,
    Record,
    Store,
    block_file,
    matching,
    payload_file,
)
from erasemap.stream_archive import Unverified
from erasemap.stream_data import Route

SCHEMA = "erasemap.missing.v1"
Piece = tuple[int, int, int]  # archive, shard, depth


@dataclass(frozen=True)
class Option:
    work: int
    pieces: tuple[Piece, ...]
    needed: Route
    mask: int

    @property
    def releases(self) -> tuple[int, ...]:
        return tuple(i for i in range(self.mask.bit_length()) if (1 << i) & self.mask)

    def rank(self) -> tuple[int, int, int, tuple[Piece, ...]]:
        return self.work, self.mask.bit_count(), -self.mask, self.pieces


class Catalog:
    """Only the signed headers are required to find reachable states."""

    def __init__(self, history: History, store: Store) -> None:
        self.history = history
        self.store = store
        self.turn = history.current.turn
        self.paths = history.routes
        self.blocks = tuple(block for path in self.paths for block in path)
        if set(self.blocks) != set(store.rows):
            raise Unverified("Unexpected roster of permitted blocks")
        self.digests = {
            (j, s, k): digest for j in range(self.turn)
            for (s, k), digest in matching(history, j, store.header(j)).items()
        }
        # A bit represents a permitted release. Adding one release takes the
        # component-wise maximum. Keep one provenance for each winning prefix.
        empty = ((0, -1),) * len(self.paths)
        portfolio = {0: empty}
        for j in range(self.turn):
            incoming = tuple(
                (max((k for v, shard, k in self.digests if v == j and s == shard), default=0), j)
                for s in range(len(self.paths))
            )
            for mask, old in list(portfolio.items()):
                portfolio[mask | (1 << j)] = tuple(map(max, old, incoming))
        options = set()
        for winners in portfolio.values():
            pieces = tuple((j, s, k) for s, (k, j) in enumerate(winners) if k)
            mask = sum(1 << j for j in {v for v, _, _ in pieces})
            needed = tuple(b for s, (k, _) in enumerate(winners) for b in self.paths[s][k:])
            options.add(Option(sum(steps(store.rows[b].count) for b in needed),
                               pieces, needed, mask))
        self.options = tuple(sorted(options, key=Option.rank))
        self.required = {x.mask: frozenset(x.needed) for x in self.options}

    def choose(self, missing: Route, limit: int, *, latest: bool = False) -> Option | None:
        if (type(limit) is not int or not 0 <= limit <= self.turn
                or type(latest) is not bool or len(set(missing)) != len(missing)
                or any(type(i) is not int for block in missing for i in block)
                or any(b not in self.store.rows for b in missing)):
            raise ValueError("Unexpected loss or release budget")
        for option in self.options:
            if option.mask.bit_count() > limit or (
                latest and option.mask not in (0, 1 << (self.turn - 1))
            ):
                continue
            if self.required[option.mask].isdisjoint(missing):
                return option
        return None


def state_bytes(state: Ensemble) -> bytes:
    return b"".join(encode(model) for model in state)


def payload_names(root: Path, plan: Option | None) -> set[str]:
    if plan is None:
        return set()
    return ({payload_file(root, j, (s, k)).name for j, s, k in plan.pieces}
            | {block_file(root, block).name for block in plan.needed})


def envelope(catalog: Catalog, missing: Route, limit: int) -> dict[str, Any]:
    store, history = catalog.store, catalog.history
    return dict(
        schema=SCHEMA, dataset=store.name, digest=store.digest, owners=store.owners,
        seed=history.seed, target=history.current.turn, tip=history.anchor.tip,
        public=history.anchor.public.hex(), missing=missing, limit=limit,
        rows=[[*b, row.count, row.digest] for b, row in sorted(store.rows.items())],
    )


def export(catalog: Catalog, journal: Path, root: Path, missing: Route, limit: int) -> str:
    """Trusted publisher. Export only a selected plan and metadata for re-planning."""
    source = catalog.store.root
    plan = catalog.choose(missing, limit)
    meta = canonical_json(envelope(catalog, missing, limit))
    root.mkdir(mode=0o755)
    for filename in payload_names(root, plan) | {
        f"{prefix}-{j}" for prefix in ("signature", "manifest") for j in range(catalog.turn)
    }:
        (root / filename).write_bytes((source / filename).read_bytes())
    (root / "journal.db").write_bytes(journal.read_bytes())
    (root / "request.json").write_bytes(meta)
    return sha256(meta).hexdigest()


@dataclass(frozen=True)
class Outcome:
    plan: Option | None
    state: Ensemble | None
    meter: Reads


def execute(root: Path, trusted: str) -> Outcome:
    """Trusted digest arrives on a separate channel, never from the input directory."""
    import json

    request = root / "request.json"
    if request.is_symlink() or request.stat().st_size > 32_768:
        raise Unverified("Unexpected request")
    raw = request.read_bytes()
    if sha256(raw).hexdigest() != trusted:
        raise Unverified("Request or anchor changed")
    obj = json.loads(raw)
    missing = tuple((owner, session) for owner, session in obj["missing"])
    permitted = {(a, b): Record(n, digest) for a, b, n, digest in obj["rows"]}
    store = Store(root, obj["dataset"], obj["digest"], tuple(obj["owners"]), permitted)
    anchor = Anchor(bytes.fromhex(obj["public"]), obj["tip"])
    meter = Reads()
    journal = Journal(root / "journal.db", store.reader(meter), obj["seed"])
    if any(q.is_symlink() or not q.is_file() for q in root.iterdir()):
        raise Unverified("Unexpected entry")
    history = journal.read(anchor)
    catalog = Catalog(history, store)
    if canonical_json(envelope(catalog, missing, obj["limit"])) != raw:
        raise Unverified("Incorrect recovery context")
    plan = catalog.choose(missing, obj["limit"])
    expected = {"journal.db", "request.json"} | payload_names(root, plan) | {
        f"{prefix}-{j}" for prefix in ("signature", "manifest") for j in range(catalog.turn)
    }
    if {p.name for p in root.iterdir()} != expected:
        raise Unverified("Unexpected or missing disclosure")
    if plan is None:
        return Outcome(None, None, meter)
    checkpoints: dict[int, tuple[int, Network]] = {}
    for j, s, k in plan.pieces:
        payload = store.payload(j, (s, k), meter)
        if len(payload) != PACK.size or sha256(payload).hexdigest() != catalog.digests[j, s, k]:
            raise Unverified("Changed checkpoint")
        checkpoints[s] = k, decode(payload)
    states = []
    work = 0
    for shard, path in enumerate(catalog.paths):
        position, model = checkpoints.get(shard, (0, Network.initialize(history.seed, shard)))
        for block in path[position:]:
            samples = history.data.parts[block]
            work += steps(len(samples))
            model = model.learn(samples)
        states.append(model)
    result = tuple(states)
    if (tuple(meter.blocks) != plan.needed or work != plan.work
            or tuple(meter.files) != tuple((s, k) for _, s, k in plan.pieces)):
        raise Unverified("Unexpected actual inputs")
    journal.read(anchor).check(result, catalog.turn)
    return Outcome(plan, result, meter)
