"""Verify and repair a compact Adam checkpoint against an externally pinned clean state."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from hashlib import sha256
from struct import Struct

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from erasemap.adam_study import Adam
from erasemap.neural_state import SIZE

P = 2**64 + 13
LIMIT = 2**64
WORDS = 3 * SIZE + 1
PACK = Struct(f">{3 * SIZE}dQ")
DOMAIN = b"erasemap.adam.repair.1\0"
POSITIONS = tuple((i, i * i, i**3) for i in range(1, WORDS + 1))
Changes = tuple[tuple[int, int], ...]
Sums = tuple[int, ...]


def encode(state: Adam) -> bytes:
    if state.steps >= LIMIT:
        raise ValueError("Step outside storage range")
    return PACK.pack(*state.weights, *state.first, *state.second, state.steps)


def decode(raw: bytes) -> Adam:
    if len(raw) != PACK.size:
        raise ValueError("Unexpected length")
    v = PACK.unpack(raw)
    return Adam(v[:SIZE], v[SIZE : 2 * SIZE], v[2 * SIZE : -1], v[-1])


def powers(raw: bytes) -> Sums:
    if len(raw) != PACK.size:
        raise ValueError("Unexpected checkpoint size")
    a = b = c = d = 0
    for (x, y, z), (v,) in zip(POSITIONS, Struct(">Q").iter_unpack(raw), strict=True):
        a += v
        b += x * v
        c += y * v
        d += z * v
    return a % P, b % P, c % P, d % P


def delta(expected: Sums, raw: bytes) -> Sums:
    return tuple((a - b) % P for a, b in zip(expected, powers(raw), strict=True))


def _sparse(d: Sums, n: int, p: int) -> Iterator[Changes]:
    a, b, c, e = d
    if not any(d):
        yield ()
        return
    det = (a * c - b * b) % p
    if not det:
        if a:
            x = b * pow(a, -1, p) % p
            if 1 <= x <= n and b * x % p == c and c * x % p == e:
                yield ((x - 1, a),)
        return
    # For two nonzero errors: d[j+2] = (x+y) d[j+1] - xy d[j].
    inv = pow(det, -1, p)
    total = (a * e - b * c) * inv % p
    product = (b * e - c * c) * inv % p
    for x in range(1, n + 1):
        y = (total - x) % p
        if x < y <= n and x * y % p == product:
            change = (b - a * y) * pow(x - y, -1, p) % p
            yield ((x - 1, change), (y - 1, (a - change) % p))
            return


def proposals(d: Sums, n: int, policy: str, *, width: int = 0, prime: int = P) -> Iterator[Changes]:
    """Four residues for two arbitrary errors, one burst, or aligned Adam slices."""
    if policy not in ("union", "sparse", "window", "paired") or not 4 <= n < prime:
        raise ValueError("Unsupported recovery family")
    if policy in ("sparse", "union"):
        yield from _sparse(d, n, prime)
    if not any(d):
        if policy in ("window", "paired"):
            yield ()
        return
    # Inverse Vandermonde rows are the Lagrange basis coefficients.
    # The same four denominators apply to every translate of a fixed shape.
    for family, offsets, starts in (
        ("window", (0, 1, 2, 3), range(1, n - 2)),
        ("paired", (0, 1, width, width + 1), range(width + 1, 2 * width)),
    ):
        if policy not in (family, "union") or (family == "paired" and not width):
            continue
        if family == "paired" and (width < 2 or 3 * width > n):
            raise ValueError("Invalid Adam array layout")
        rows = []
        for x in offsets:
            u, v, w = (q for q in offsets if q != x)
            inv = pow((x - u) * (x - v) * (x - w), -1, prime)
            rows.append((x, u + v + w, u * v + u * w + v * w, u * v * w, inv))
        a, b, c, e = d
        for base in starts:
            # Shift the four power sums to coordinates relative to base.
            r = b - base * a
            s = c - base * (b + r)
            # d3 - 3*x*d2 + 3*x*x*d1 - x*x*x*d0
            t = e - 3 * base * c + 3 * base * base * b - base**3 * a
            yield tuple(
                (base + x - 1, v)
                for x, i, j, k, inv in rows
                if (v := (t - i * s + j * r - k * a) * inv % prime)
            )


def patch(raw: bytes, changes: Changes) -> bytes | None:
    buf = bytearray(raw)
    for i, diff in changes:
        j = i * 8
        new = (int.from_bytes(raw[j : j + 8], "big") + diff) % P
        if new >= LIMIT:
            return None
        buf[j : j + 8] = new.to_bytes(8, "big")
    return bytes(buf)


@dataclass(frozen=True)
class Recovery:
    state: Adam | None
    changed: tuple[int, ...]
    attempts: int


def recover(raw: bytes, digest: bytes, sums: Sums, policy: str = "union") -> Recovery:
    """Use authenticated reference fields only. Do not deserialize unverified state."""
    if len(raw) != PACK.size or len(digest) != 32:
        raise ValueError("Invalid lengths")
    if sha256(raw).digest() == digest:
        return Recovery(decode(raw), (), 0)
    attempts = 0
    for changes in proposals(delta(sums, raw), WORDS, policy, width=SIZE):
        data = patch(raw, changes)
        if data is not None:
            attempts += 1
            if sha256(data).digest() == digest:
                return Recovery(decode(data), tuple(i for i, _ in changes), attempts)
    return Recovery(None, (), attempts)


def issue(clean: Adam, context: bytes, key: Ed25519PrivateKey) -> bytes:
    """The caller pins this one specific clean reference out of band."""
    raw = encode(clean)
    payload = (
        sha256(context).digest()
        + sha256(raw).digest()
        + b"".join(v.to_bytes(9, "big") for v in powers(raw))
    )
    return payload + key.sign(DOMAIN + payload)


def restore(
    raw: bytes, context: bytes, record: bytes, pin: bytes, key: Ed25519PublicKey
) -> Recovery:
    if (
        not context
        or len(record) != 164
        or sha256(record).digest() != pin
        or record[:32] != sha256(context).digest()
    ):
        raise ValueError("Unexpected record or training event")
    try:
        key.verify(record[100:], DOMAIN + record[:100])
    except InvalidSignature:
        raise ValueError("Unverified recovery record") from None
    sums = tuple(int.from_bytes(record[i : i + 9], "big") for i in range(64, 100, 9))
    if any(v >= P for v in sums):
        raise ValueError("Invalid field element")
    return recover(raw, record[32:64], sums)
