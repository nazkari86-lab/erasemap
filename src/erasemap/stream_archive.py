"""Authenticate a replay boundary, then reuse only prefixes of the new training run."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, replace
from hashlib import sha256
from typing import Any, TypeAlias

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from erasemap.neural_replay import Ensemble
from erasemap.neural_state import SHARDS, Network, steps
from erasemap.proof_bundle import canonical_json, commitment
from erasemap.stream_data import Data, Route, Routes

Key: TypeAlias = tuple[int, int]
DOMAIN = "erasemap.stream-prefix.v1"


class Unverified(ValueError):
    """An unusable trust anchor stops recovery before any checkpoint is read."""


@dataclass(frozen=True)
class Snapshot:
    # Each immutable file binds identity, order, dataset digest and optimizer state.
    files: Mapping[Key, bytes]
    manifest: bytes
    signature: bytes

    @property
    def pin(self) -> str:
        return sha256(self.manifest).hexdigest()

    def verify(self, public: Ed25519PublicKey, pin: str) -> dict[str, Any]:
        try:
            public.verify(self.signature, self.manifest)
        except (InvalidSignature, ValueError) as error:
            raise Unverified("Invalid archive signature") from error
        if pin != self.pin:
            raise Unverified("Rollback or unknown archive head")
        manifest: dict[str, Any] = json.loads(self.manifest)
        if manifest["domain"] != DOMAIN:
            raise Unverified("Unknown archive domain")
        return manifest

    def damage(self, key: Key, corrupt: bool) -> Snapshot:
        files = dict(self.files)
        data = files.pop(key)
        if corrupt:
            files[key] = data[:-1] + bytes([data[-1] ^ 1])
        return replace(self, files=files)


@dataclass(frozen=True)
class Replay:
    state: Ensemble
    steps: int
    prefixes: tuple[int, ...]
    archive: Snapshot
    routes: Routes


def _stamp(data: Data, seed: int, shard: int, route: Route) -> str:
    return commitment((DOMAIN, data.digest, seed, shard, route))


def _save(data: Data, seed: int, shard: int, route: Route, state: Network) -> bytes:
    return canonical_json([_stamp(data, seed, shard, route), state.weights, state.velocity])


def _load(
    data: Data,
    seed: int,
    shard: int,
    route: Route,
    raw: bytes,
    digest: str,
) -> Network | None:
    if not raw or sha256(raw).hexdigest() != digest:
        return None
    try:
        stamp, weights, momentum = json.loads(raw)
        if stamp == _stamp(data, seed, shard, route):
            return Network(tuple(weights), tuple(momentum))
    except (TypeError, ValueError, RecursionError):
        pass
    return None


@dataclass(frozen=True)
class Head:
    pin: str
    turn: int
    deleted: tuple[int, ...]


class Chain:
    """Keep the trusted head and key outside the replaceable checkpoint files."""

    def __init__(self, data: Data, seed: int, policy: str) -> None:
        if policy not in {"shards", "all", "bounded"}:
            raise ValueError("Unknown archive policy")
        self.data = data
        self.seed = seed
        self.policy = policy
        self.key = Ed25519PrivateKey.generate()
        self.head = Head("", -1, ())

    def _requested(self, deleted: tuple[int, ...], turn: int) -> Routes:
        # Build chronology solely from the trusted event cursor, not from a restored file.
        return self.data.routes(tuple(
            block for r in range(turn + 1)
            for block in self.data.arrivals(r) if block[0] not in deleted
        ))

    def _keep(self, pos: int, n: int) -> bool:
        if pos == n:
            return True
        return self.policy == "all" or (self.policy == "bounded" and pos in (2, 4))

    def _open(self, snapshot: Snapshot) -> dict[Key, str]:
        meta = snapshot.verify(self.key.public_key(), self.head.pin)
        if (
            meta["turn"] != self.head.turn
            or tuple(meta["deleted"]) != self.head.deleted
            or meta["data"] != self.data.digest
            or meta["seed"] != self.seed
            or meta["policy"] != self.policy
        ):
            raise Unverified("Recovery scope changed")
        return {(s, k): digest for s, k, digest in meta["inventory"]}

    def fault(self, snapshot: Snapshot, owner: int, corrupt: bool) -> tuple[Snapshot, Key]:
        """Drop the deepest usable intermediate on the affected shard if possible."""
        known = self._open(snapshot)
        old = self._requested(self.head.deleted, self.head.turn)
        shard = self.data.owners.index(owner) % SHARDS
        boundary = old[shard].index((owner, 1))
        interior = [k for k in known if k[1] < len(old[k[0]])]
        if not interior:
            raise ValueError("No intermediate file to damage")
        usable = [k for k in interior if k[0] == shard and k[1] <= boundary]
        key = max(usable or interior)
        return snapshot.damage(key, corrupt), key

    def advance(self, past: Snapshot | None = None, owner: int | None = None) -> Replay:
        turn = self.head.turn + 1
        deleted = self.head.deleted
        inventory: dict[Key, str] = {}
        if turn == 0:
            if past is not None or owner is not None:
                raise Unverified("Expected clean initialization")
        else:
            if (
                past is None or type(owner) is not int
                or owner not in self.data.owners or owner in deleted
            ):
                raise Unverified("Missing archive or invalid deletion")
            inventory = self._open(past)
            deleted += (owner,)
        routes = self._requested(deleted, turn)
        work = 0
        saved: dict[Key, bytes] = {}
        states = []
        prefixes = []
        applied = []
        for shard, route in enumerate(routes):
            model = Network.initialize(self.seed, shard)
            used = 0
            if past is not None:
                for k in range(1, len(route) + 1):
                    key = (shard, k)
                    raw = past.files.get(key, b"")
                    loaded = _load(
                        self.data, self.seed, shard, route[:k], raw, inventory.get(key, "")
                    )
                    if loaded is not None:
                        # The order is increasing, so the last match saves the most steps.
                        model, used = loaded, k
                        if self._keep(k, len(route)):
                            saved[key] = raw
            prefixes.append(used)
            # A validated stamp authenticates the blocks in the loaded prefix.
            seen = list(route[:used])
            for pos in range(used + 1, len(route) + 1):
                rows = self.data.parts[route[pos - 1]]
                model = model.learn(rows)
                seen.append(route[pos - 1])
                work += steps(len(rows))
                if self._keep(pos, len(route)):
                    saved[shard, pos] = _save(self.data, self.seed, shard, route[:pos], model)
            states.append(model)
            applied.append(tuple(seen))
        manifest = canonical_json(dict(
            domain=DOMAIN, data=self.data.digest, seed=self.seed, policy=self.policy,
            deleted=deleted, turn=turn, previous=self.head.pin,
            inventory=[
                (s, k, sha256(raw).hexdigest()) for (s, k), raw in sorted(saved.items())
            ],
        ))
        archive = Snapshot(saved, manifest, self.key.sign(manifest))
        self.head = Head(archive.pin, turn, deleted)
        return Replay(tuple(states), work, tuple(prefixes), archive, tuple(applied))
