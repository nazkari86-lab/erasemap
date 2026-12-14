"""File-backed replay for the bounded stream testbed. Authorize before opening payloads."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from struct import Struct

from erasemap.continuation import FEATURES
from erasemap.neural_replay import Ensemble
from erasemap.neural_state import Network, Samples, steps
from erasemap.release_journal import Anchor, History, Journal
from erasemap.resilient_replay import PACK, PARITY, _tag, decode, recover
from erasemap.stream_archive import Key, Snapshot, Unverified
from erasemap.stream_data import Block, Data, Route, Stream

ROW = Struct(f">B{FEATURES}d")
MAX_MANIFEST = 16384


def _read(path: Path, limit: int) -> bytes:
    try:
        with path.open("rb") as f:
            raw = f.read(limit + 1)
    except OSError as error:
        raise Unverified("Required recovery file is unavailable") from error
    if len(raw) > limit:
        raise Unverified("Oversized recovery file")
    return raw


def block_file(root: Path, key: Block) -> Path:
    return root / f"block-{key[0]}-{key[1]}.bin"


def payload_file(root: Path, turn: int, key: Key) -> Path:
    return root / f"state-{turn}-{key[0]}-{key[1]}.bin"


@dataclass(frozen=True)
class Record:
    count: int
    digest: str


@dataclass
class Reads:
    blocks: list[Block] = field(default_factory=list)
    files: list[Key] = field(default_factory=list)
    skipped: list[Key] = field(default_factory=list)
    block_bytes: int = 0
    state_bytes: int = 0


@dataclass(frozen=True)
class Store:
    """Only paths, roster and trusted per-block metadata. No data or trained state."""

    root: Path
    name: str
    digest: str
    owners: tuple[int, ...]
    rows: Mapping[Block, Record]

    @classmethod
    def export(cls, root: Path, data: Data, allowed: Route) -> Store:
        root.mkdir(mode=0o700)
        records = {}
        data.routes(allowed)
        for block in allowed:
            rows = data.parts[block]
            raw = b"".join(ROW.pack(label, *x) for label, x in rows)
            block_file(root, block).write_bytes(raw)
            records[block] = Record(len(rows), sha256(raw).hexdigest())
        return cls(root, data.name, data.digest, data.owners, records)

    def reader(self, meter: Reads) -> DiskStream:
        return DiskStream(self.name, self.digest, self.owners, Reader(self, meter), ())

    def save(self, turn: int, snap: Snapshot, keys: set[Key]) -> None:
        (self.root / f"manifest-{turn}").write_bytes(snap.manifest)
        (self.root / f"signature-{turn}").write_bytes(snap.signature)
        for key in keys:
            payload_file(self.root, turn, key).write_bytes(snap.files[key])

    def header(self, turn: int) -> Snapshot:
        return Snapshot(
            {}, _read(self.root / f"manifest-{turn}", MAX_MANIFEST),
            _read(self.root / f"signature-{turn}", 64),
        )

    def payload(self, turn: int, key: Key, meter: Reads) -> bytes:
        meter.files.append(key)
        raw = _read(payload_file(self.root, turn, key), PACK.size)
        meter.state_bytes += len(raw)
        return raw


@dataclass(frozen=True)
class Reader(Mapping[Block, Samples]):
    store: Store
    meter: Reads

    def __iter__(self) -> Iterator[Block]:
        return iter(self.store.rows)

    def __len__(self) -> int:
        return len(self.store.rows)

    def __getitem__(self, block: Block) -> Samples:
        self.meter.blocks.append(block)
        if block not in self.store.rows:
            raise Unverified("Training block outside this export")
        expected = self.store.rows[block]
        raw = _read(block_file(self.store.root, block), expected.count * ROW.size)
        self.meter.block_bytes += len(raw)
        if (len(raw) != expected.count * ROW.size
                or sha256(raw).hexdigest() != expected.digest):
            raise Unverified("Training block changed")
        return tuple((r[0], r[1:]) for r in ROW.iter_unpack(raw))


@dataclass(frozen=True)
class DiskStream(Stream):
    parts: Reader

    def sizes(self) -> dict[Block, int]:
        return {k: row.count for k, row in self.parts.store.rows.items()}


@dataclass(frozen=True)
class Verified:
    state: Ensemble
    starts: tuple[int, ...]
    work: int
    reads: Reads


def matching(
    history: History, turn: int, header: Snapshot,
) -> dict[Key, str]:
    if type(turn) is not int or not 0 <= turn < history.current.turn:
        raise Unverified("Expected an older generation")
    paths = history.routes
    result = {}
    for key, (tag, digest) in history.inventory(header, turn).items():
        s, k = key
        if key != PARITY and 0 < k <= len(paths[s]) and tag == _tag(paths[s][:k]):
            result[key] = digest
    return result


def _eligible(
    history: History, turn: int, store: Store, meter: Reads, eager: bool,
) -> Mapping[Key, bytes]:
    header = store.header(turn)
    if eager:
        inventory = history.inventory(header, turn)
        files = {key: store.payload(turn, key, meter) for key in inventory}
        return recover(files, inventory, history.routes).payloads

    wanted = matching(history, turn, header)
    selected: dict[Key, bytes] = {}
    done = set()
    for key in sorted(wanted, reverse=True):
        shard, _ = key
        if shard in done:
            continue
        try:
            raw = store.payload(turn, key, meter)
        except Unverified:
            meter.skipped.append(key)
            continue
        if len(raw) != PACK.size or sha256(raw).hexdigest() != wanted[key]:
            meter.skipped.append(key)
            continue
        selected[key] = raw
        done.add(shard)
    return selected


def restore(
    store: Store, journal_path: Path, seed: int, anchor: Anchor, turn: int,
    *, method: str = "restricted",
) -> Verified:
    """Restore the pinned state only. This entry point has no private signing key."""
    meter = Reads()
    data = store.reader(meter)
    journal = Journal(journal_path, data, seed)
    history = journal.read(anchor)
    if method not in ("restricted", "full", "eager"):
        raise ValueError("Unknown recovery method")
    if type(turn) is not int or not 0 <= turn < history.current.turn:
        raise Unverified("Wrong recovery source")
    pieces = {} if method == "full" else _eligible(history, turn, store, meter, method == "eager")
    work = 0
    starts = []
    states = []
    for shard, path in enumerate(history.routes):
        pos = max((k for s, k in pieces if s == shard), default=0)
        starts.append(pos)
        state = decode(pieces[shard, pos]) if pos else Network.initialize(seed, shard)
        for block in path[pos:]:
            samples = data.parts[block]
            state = state.learn(samples)
            work += steps(len(samples))
        states.append(state)
    output = tuple(states)
    journal.read(anchor).check(output, history.current.turn)
    return Verified(output, tuple(starts), work, meter)
