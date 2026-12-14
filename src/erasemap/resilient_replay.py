"""Fixed-length optimizer states with signed membership, eligibility and optional parity."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from hashlib import sha256
from struct import Struct

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from erasemap.neural_replay import Ensemble
from erasemap.neural_state import SIZE, Network, steps
from erasemap.proof_bundle import canonical_json, commitment
from erasemap.stream_archive import DOMAIN, Head, Key, Snapshot, Unverified
from erasemap.stream_data import ROUNDS, Data, Route, Routes
from erasemap.stream_layout import LIMIT, POLICIES, place

FORMAT = "erasemap.state.be64.xor.v1"
PARITY = (-1, 0)
PACK = Struct(f">{2 * SIZE}d")


def encode(state: Network) -> bytes:
    return PACK.pack(*state.weights, *state.velocity)


def decode(raw: bytes) -> Network:
    numbers = PACK.unpack(raw)
    return Network(numbers[:SIZE], numbers[SIZE:])


def parity(parts: Iterable[bytes]) -> bytes:
    value = 0
    for raw in parts:
        if len(raw) != PACK.size:
            raise ValueError("Unexpected encoded length")
        value ^= int.from_bytes(raw, "big")
    return value.to_bytes(PACK.size, "big")


def _tag(path: Route) -> str:
    return commitment((FORMAT, path))


@dataclass(frozen=True)
class Recovery:
    payloads: Mapping[Key, bytes]
    bad: tuple[Key, ...]
    repaired: Key | None
    parity_reads: int


def recover(
    contents: Mapping[Key, bytes],
    inventory: dict[Key, tuple[str, str]],
    routes: Routes,
) -> Recovery:
    """Use the signed inventory only. Decode no prefix affected by the new request."""
    valid: dict[Key, bytes] = {}
    eligible: set[Key] = set()
    bad: list[Key] = []
    for key, (tag, digest) in inventory.items():
        piece = contents.get(key, b"")
        if len(piece) == PACK.size and sha256(piece).hexdigest() == digest:
            valid[key] = piece
        else:
            bad.append(key)
        s, k = key
        if key != PARITY and 0 < k <= len(routes[s]) and tag == _tag(routes[s][:k]):
            eligible.add(key)

    repaired = None
    reads = 0
    if len(bad) == 1 and bad[0] in eligible and PARITY in valid:
        key = bad[0]
        # Unaffected and revoked blobs enter the XOR as bytes. Only the missing
        # eligible state may be reconstructed, and it must match its signed digest.
        raw = parity(valid.values())
        reads = len(valid)
        if sha256(raw).hexdigest() == inventory[key][1]:
            valid[key] = raw
            repaired = key
    return Recovery(
        {key: valid[key] for key in sorted(eligible) if key in valid},
        tuple(bad), repaired, reads,
    )


@dataclass(frozen=True)
class Result:
    archive: Snapshot
    routes: Routes
    state: Ensemble
    work: int
    start: tuple[int, ...]
    recovery: Recovery

    def fault(self, owner: int, corrupt: bool) -> tuple[Snapshot, Key]:
        interior = [
            (s, k) for s, k in self.archive.files if s >= 0 and k < len(self.routes[s])
        ]
        if not interior:
            raise ValueError("No intermediate state")
        useful = [
            (s, k) for s, k in interior if (owner, 1) in self.routes[s][k:]
        ]
        lost = max(useful or interior)
        return self.archive.damage(lost, corrupt), lost


class Resilient:
    """Only current events reach placement. The operator holds the trusted cursor."""

    def __init__(self, data: Data, seed: int, policy: str) -> None:
        if policy not in POLICIES:
            raise ValueError("Invalid retention policy")
        self.data = data
        self.seed = seed
        self.policy = policy
        self.head = Head("", -1, ())
        self.signer = Ed25519PrivateKey.generate()
        self.costs = {k: steps(len(rows)) for k, rows in data.parts.items()}

    def _paths(self, deleted: tuple[int, ...], turn: int) -> Routes:
        return self.data.routes(tuple(
            b for i in range(turn + 1) for b in self.data.arrivals(i) if b[0] not in deleted
        ))

    def _read(self, past: Snapshot, routes: Routes) -> Recovery:
        meta = past.verify(self.signer.public_key(), self.head.pin)
        if (
            meta.get("codec") != FORMAT or meta.get("turn") != self.head.turn
            or meta.get("policy") != self.policy or meta.get("seed") != self.seed
            or meta.get("data") != self.data.digest
            or meta.get("deleted") != list(self.head.deleted)
        ):
            raise Unverified("Wrong parity archive context")
        inventory = {(s, k): (tag, digest) for s, k, tag, digest in meta["inventory"]}
        return recover(past.files, inventory, routes)

    def _seal(
        self, routes: Routes, deleted: tuple[int, ...], pieces: dict[Key, bytes]
    ) -> Snapshot:
        if self.policy.endswith("_xor"):
            pieces[PARITY] = parity(pieces.values())
        if len(pieces) > len(routes) + LIMIT:
            raise ValueError("Payload cap exceeded")
        manifest = canonical_json(dict(
            domain=DOMAIN, codec=FORMAT, data=self.data.digest, seed=self.seed,
            policy=self.policy, deleted=deleted, turn=self.head.turn + 1,
            previous=self.head.pin, inventory=[
                (s, k, FORMAT if s == -1 else _tag(routes[s][:k]), sha256(raw).hexdigest())
                for (s, k), raw in sorted(pieces.items())
            ],
        ))
        return Snapshot(pieces, manifest, self.signer.sign(manifest))

    def advance(self, past: Snapshot | None = None, owner: int | None = None) -> Result:
        turn = self.head.turn + 1
        deleted = self.head.deleted
        if turn == 0:
            if past is not None or owner is not None:
                raise Unverified("Initial state expected")
        else:
            if (past is None or turn > ROUNDS or type(owner) is not int
                    or owner not in self.data.owners or owner in deleted):
                raise Unverified("Invalid request")
            deleted += (owner,)
        routes = self._paths(deleted, turn)
        recovered = (
            self._read(past, routes) if past else Recovery({}, (), None, 0)
        )
        used = tuple(
            max((k for j, k in recovered.payloads if j == s), default=0)
            for s in range(len(routes))
        )
        # Plan before learning; no otherwise unnecessary states need to be materialized.
        available = set(recovered.payloads) | {
            (s, k) for s, path in enumerate(routes)
            for k in range(used[s] + 1, len(path) + 1)
        }
        keep = set(place(routes, self.costs, available, self.policy))
        keep.update((s, len(path)) for s, path in enumerate(routes) if path)
        output = {k: raw for k, raw in recovered.payloads.items() if k in keep}
        states = []
        work = 0
        applied = []
        for s, path in enumerate(routes):
            start = used[s]
            model = (
                decode(recovered.payloads[s, start]) if start
                else Network.initialize(self.seed, s)
            )
            seen = list(path[:start])
            for pos, block in enumerate(path[start:], start + 1):
                model = model.learn(self.data.parts[block])
                seen.append(block)
                work += self.costs[block]
                if (s, pos) in keep:
                    output[s, pos] = encode(model)
            states.append(model)
            applied.append(tuple(seen))
        if set(output) != keep or tuple(applied) != routes:
            raise ValueError("Incomplete replay")
        archive = self._seal(routes, deleted, output)
        self.head = Head(archive.pin, turn, deleted)
        return Result(archive, tuple(applied), tuple(states), work, used, recovered)
