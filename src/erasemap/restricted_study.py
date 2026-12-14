"""Paired file-access traces and controlled timing of historical recovery."""

from __future__ import annotations

import copy
from dataclasses import dataclass, replace
from hashlib import sha256
from itertools import chain
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns, process_time_ns
from typing import Any

from erasemap.neural_state import SEEDS, classify, steps
from erasemap.release_journal import POLICY, Anchor, Journal, batches, fingerprint
from erasemap.resilient_replay import PACK, PARITY, Resilient
from erasemap.restricted_replay import ROW, Reads, Store, Verified, matching, restore
from erasemap.stream_archive import Head, Snapshot, Unverified
from erasemap.stream_data import ROUNDS, Block, Data, Route, load_data
from erasemap.stream_study import Reference, _refit

SCHEMA = "erasemap.restricted.v1"
METHODS = ("restricted", "eager", "sequential", "full")
ORDERS = ((0, 1, 3, 2), (1, 2, 0, 3), (2, 3, 1, 0), (3, 0, 2, 1))


@dataclass
class Published:
    trainer: Resilient
    journal: Journal
    pin: Anchor
    store: Store
    traces: list[Route]
    work: list[int]
    archives: list[Snapshot]

    @classmethod
    def prepare(cls, path: Path, data: Data, seed: int) -> Published:
        store = Store.export(path / "history", data, tuple(data.parts))
        disk = store.reader(Reads())
        journal = Journal(path / "publisher.db", disk, seed)
        trainer = Resilient(disk, seed, POLICY)
        anchor = journal.initialize(trainer.signer.public_key())
        result = trainer.advance()
        pin = journal.publish(anchor, result)
        store.save(0, result.archive, set(result.archive.files))
        return cls(trainer, journal, pin, store, [], [], [result.archive])

    def advance(self, owner: int) -> None:
        meter = Reads()
        self.trainer.data = self.store.reader(meter)
        result = self.trainer.advance(self.archives[-1], owner)
        self.pin = self.journal.publish(self.pin, result, owner)
        self.traces.append(tuple(meter.blocks))
        self.work.append(result.work)
        if len(self.archives) < ROUNDS:
            self.store.save(len(self.archives), result.archive, set(result.archive.files))
        self.archives.append(result.archive)

    def export(self, root: Path, data: Data) -> Store:
        h = self.journal.read(self.pin)
        short = Store.export(root, data, batches(data, h.current.deleted))
        for turn, snap in enumerate(self.archives[:-1]):
            short.save(turn, snap, set(matching(h, turn, snap)))
        return short

    def sequential(self, source: int) -> Verified:
        """Reproduce each original update on public data, including temporary signatures."""
        meter = Reads()
        db = replace(self.journal, data=self.store.reader(meter))
        history = db.read(self.pin)
        old = history.chain[source]
        runner = copy.copy(self.trainer)
        runner.data = db.data
        runner.head = Head(old.archive, source, old.deleted)
        snap = self.store.header(source)
        inventory = history.inventory(snap, source)
        snap = replace(snap, files={
            key: self.store.payload(source, key, meter) for key in inventory
        })
        work = 0
        for event in history.chain[source+1:]:
            result = runner.advance(snap, event.deleted[-1])
            snap = result.archive
            if snap.pin != event.archive:
                raise Unverified("Recovered intermediate file differs")
            work += result.work
        db.read(self.pin).check(result.state, history.current.turn)
        return Verified(result.state, result.start, work, meter)


def project(
    pub: Published, source: int, current: Verified, data: Data,
) -> dict[str, Any]:
    history = pub.journal.read(pub.pin)
    removed = history.current.deleted
    target = len(removed)
    stale = pub.archives[source]
    routes = data.routes(batches(data, history.chain[source].deleted))
    revoked = {
        (s, k) for s, k in stale.files
        if (s, k) != PARITY and any(b[0] in removed for b in routes[s][:k])
    }
    allowed = set(matching(history, source, stale))
    reads = current.reads
    if (reads.skipped or set(reads.files) - allowed or set(reads.files) & revoked
            or len(reads.files) != sum(k > 0 for k in current.starts)
            or reads.state_bytes != len(reads.files) * PACK.size):
        raise ValueError("Unexpected checkpoint access")
    seq = list(chain.from_iterable(pub.traces[source:target]))

    def count(blocks: list[Block], banned: bool = False) -> int:
        return sum(pub.store.rows[b].count for b in blocks if not banned or b[0] in removed)

    if (count(reads.blocks, True) or len(reads.blocks) != len(set(reads.blocks))
            or count(reads.blocks) * ROW.size != reads.block_bytes):
        raise ValueError("Unexpected training input")
    return dict(
        source=source, target=target, seq_rows=count(seq), seq_forbidden=count(seq, True),
        direct_rows=count(reads.blocks), direct_forbidden=count(reads.blocks, True),
        full_rows=sum(pub.store.rows[b].count for b in batches(data, removed)),
        eligible_used=len(reads.files), revoked_files=len(revoked),
        opened=[list(k) for k in reads.files], payloads=len(stale.files),
        fingerprint=fingerprint(current.state),
        steps=current.work, sequence_steps=sum(pub.work[source:target]),
        block_bytes=reads.block_bytes, state_bytes=reads.state_bytes,
        training_blocks=[list(b) for b in reads.blocks],
        forbidden_blocks=[list(b) for b in seq if b[0] in removed],
    )


def audit(
    name: str, seed: int, start: int, reference: Reference | None = None
) -> dict[str, Any]:
    data = load_data(name)
    requests = data.events(start)
    pairs = []
    labels = tuple(y for y, _ in data.test)
    with TemporaryDirectory(prefix="erasemap-permissions-") as tmp:
        root = Path(tmp)
        pub = Published.prepare(root, data, seed)
        for t, owner in enumerate(requests, 1):
            pub.advance(owner)
            active = batches(data, requests[:t])
            truth = _refit(data, seed, active)
            pub.journal.read(pub.pin).check(truth, t)
            if reference:
                targets = classify(tuple(m.predict(data.test) for m in truth))
                reference(dict(
                    dataset=name, seed=seed, start=start, round=t, deleted=list(requests[:t]),
                    training_rows=sum(len(data.parts[b]) for b in active),
                    steps=sum(steps(len(data.parts[b])) for b in active),
                    correct=sum(x == y for x, y in zip(labels, targets, strict=True)),
                    labels_sha256=sha256(bytes(targets)).hexdigest(),
                ), truth)
            short = pub.export(root / f"current-{t}", data)
            for j in range(t):
                result = restore(short, pub.journal.path, seed, pub.pin, j)
                if result.state != truth:
                    raise ValueError("Different target weights or optimizer")
                pairs.append(project(pub, j, result, data))
    return dict(schema=SCHEMA, dataset=name, seed=seed, start=start, pairs=pairs)


def timed_case(name: str, seed: int, start: int, source: int,
               target: int = ROUNDS) -> dict[str, Any]:
    if (type(seed) is not int or seed not in SEEDS or type(target) is not int
            or target not in range(1, ROUNDS + 1) or type(source) is not int
            or source not in range(target)):
        raise ValueError("Invalid timing case")
    data = load_data(name)
    with TemporaryDirectory(prefix="erasemap-timing-") as tmp:
        root = Path(tmp)
        pub = Published.prepare(root, data, seed)
        removed = data.events(start)[:target]
        for owner in removed:
            pub.advance(owner)
        short = pub.export(root / "permitted", data)
        ref = _refit(data, seed, batches(data, removed))
        pub.journal.read(pub.pin).check(ref, target)
        access = project(pub, source, restore(short, pub.journal.path, seed, pub.pin, source), data)

        def trial(method: str) -> dict[str, Any]:
            store = pub.store if method == "eager" else short
            cpu = process_time_ns()
            begin = perf_counter_ns()
            if method == "sequential":
                state = pub.sequential(source)
            else:
                state = restore(store, pub.journal.path, seed, pub.pin, source, method=method)
            elapsed = perf_counter_ns() - begin
            used = process_time_ns() - cpu
            if state.state != ref or state.reads.skipped:
                raise ValueError("Invalid timed result")
            trace = state.reads
            return dict(
                method=method, ns=elapsed, cpu_ns=used, steps=state.work,
                forbidden_rows=sum(
                    pub.store.rows[k].count for k in trace.blocks if k[0] in removed
                ),
                block_bytes=trace.block_bytes, state_bytes=trace.state_bytes,
                files=len(trace.files), fingerprint=fingerprint(state.state),
            )

        warm = [trial(m) for m in METHODS]
        samples = [[trial(METHODS[i]) for i in order] for order in ORDERS]
        return dict(dataset=name, seed=seed, start=start, source=source, target=target,
                    access=access, warmup=warm, samples=samples)
