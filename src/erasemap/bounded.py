"""Exact final scores from a complete physical score list and bounded changes.

A bound is supplied by the publisher, never estimated from previous queries.
The interval optimizer needs no vectors or knowledge of the query distribution.
"""

from dataclasses import dataclass
from hashlib import sha256
from heapq import heappush, heapreplace
from math import isqrt

from erasemap.overlay import _rows
from erasemap.robust import _distance2, _dot, _vector


def _select(intervals, read, k):
    """Best possible first. A known winner must have an exact score, including at ties."""
    if type(k) is not int or not 1 <= k <= len(intervals) or not callable(read):
        raise ValueError("Expected 1 <= k <= size and a score reader")
    best = []
    for j in sorted(range(len(intervals)), key=lambda i: (-intervals[i][1], i)):
        lo, hi = intervals[j]
        if len(best) == k and (hi, -j) <= best[0]:
            break
        score = lo if lo == hi else read(j)
        if type(score) is not int or not lo <= score <= hi:
            raise ValueError("Target outside its certified interval")
        key = (score, -j)
        if len(best) < k:
            heappush(best, key)
        elif best[0] < key:
            heapreplace(best, key)
    return sorted((-score, -neg_id) for score, neg_id in best)


def rank(scores, bounds, read, k=5):
    """Trusted integer [score-radius, score+radius] per ID, read(j) returns exact score."""
    if not isinstance(scores, (list, tuple)) or not isinstance(bounds, (list, tuple)):
        raise ValueError("Expected scores and radii")
    centers = _vector(scores, len(scores))
    radii = _vector(bounds, len(centers))
    if min(radii) < 0:
        raise ValueError("Negative radius")
    return _select([(s - r, s + r) for s, r in zip(centers, radii, strict=True)], read, k)


def interval(norm, target_norm, distance, score, query_norm):
    """Exact integer enclosure from squared lengths and q.u, using unbounded integers."""
    if not distance or not query_norm:
        return score, score
    if not norm:
        radius = isqrt(query_norm * distance)
        return -radius, radius
    # Project both query and displacement onto the physical vector and its complement.
    dot_delta = (target_norm - norm - distance) // 2
    residual = (query_norm * norm - score * score) * (distance * norm - dot_delta * dot_delta)
    spread = isqrt(residual)
    center = score * (norm + dot_delta)
    return -((spread - center) // norm), (center + spread) // norm


def _pin(row):
    return sha256(str(row).encode("ascii")).digest()


@dataclass(frozen=True, slots=True)
class _Change:
    index: int
    old: bytes
    clean: bytes
    distance: int
    target_norm: int
    old_norm: int


@dataclass(frozen=True, slots=True)
class Manifest:
    """Trusted publication metadata with no target vectors. A changed row is old or clean."""

    dimension: int
    changes: tuple[_Change, ...]
    fixed: tuple[tuple[int, bytes], ...]

    @classmethod
    def freeze(cls, old, clean):
        a = _rows(old)
        b = _rows(clean, len(a), len(a[0]))
        changes = []
        fixed = []
        for j, (u, v) in enumerate(zip(a, b, strict=True)):
            if u == v:
                fixed.append((j, _pin(u)))
            else:
                changes.append(
                    _Change(j, _pin(u), _pin(v), _distance2(u, v), _dot(v, v), _dot(u, u))
                )
        return cls(len(a[0]), tuple(changes), tuple(fixed))

    def bind(self, current):
        rows = _rows(current, len(self.changes) + len(self.fixed), self.dimension)
        for j, pin in self.fixed:
            if _pin(rows[j]) != pin:
                raise ValueError("Unexpected fixed vector")
        pending = []
        for record in self.changes:
            stamp = _pin(rows[record.index])
            if stamp == record.old:
                pending.append(record)
            elif stamp != record.clean:
                raise ValueError("Unknown vector version")
        return Snapshot(self.dimension, rows, tuple(pending))


@dataclass(frozen=True, slots=True)
class Snapshot:
    dimension: int
    rows: tuple[tuple[int, ...], ...]
    pending: tuple[_Change, ...]

    def query(self, q, fetch, k=5, *, project=True):
        """fetch(j) can read just one immutable clean vector, e.g. from a separate store."""
        q = _vector(q, self.dimension)
        if type(project) is not bool or not callable(fetch):
            raise ValueError("Invalid reader or mode")
        return self._search(q, [_dot(q, x) for x in self.rows], fetch, k, project)

    def _search(self, q, scores, fetch, k, project):
        """Internal fast path for already validated full dot products from this snapshot."""
        q2 = _dot(q, q)
        limits = [(s, s) for s in scores]
        pins = {}
        for patch in self.pending:
            j = patch.index
            s = scores[j]
            if project:
                limits[j] = interval(patch.old_norm, patch.target_norm, patch.distance, s, q2)
            else:
                radius = isqrt(patch.distance * q2)
                limits[j] = (s - radius, s + radius)
            pins[j] = patch.clean
        accessed = []

        def exact(j):
            row = _vector(fetch(j), self.dimension)
            if _pin(row) != pins[j]:
                raise ValueError("Fetched vector differs from the published version")
            accessed.append(j)
            return _dot(row, q)

        answer = _select(limits, exact, k)
        return answer, accessed


def checked_queries(queries, ids, reference, dimension):
    """Bind cached vectors to stable IDs in a trusted target query table.

    The caller must obtain reference and clean catalogue from the same generation.
    An unregistered ID is not interchangeable with an unchanged query.
    """
    vectors = _rows(queries, dim=dimension)
    if not isinstance(ids, (tuple, list)) or len(ids) != len(vectors):
        raise ValueError("Supply one query ID per vector")
    if not isinstance(reference, dict):
        raise ValueError("Expected a target query table keyed by ID")
    checked, replaced = [], []
    for i, (key, cached) in enumerate(zip(ids, vectors, strict=True)):
        if not isinstance(key, str) or not key.strip() or key not in reference:
            raise ValueError(f"Missing target for query at index {i}")
        target = _vector(reference[key], dimension)
        if cached != target:
            replaced.append(i)
        checked.append(target)
    return tuple(checked), replaced


def resolve(data, *, require_reference=False):
    required = {"old", "clean", "current", "queries"}
    optional = {"query_ids", "clean_queries"}
    if not isinstance(data, dict) or not required <= data.keys() <= required | optional | {"k"}:
        raise ValueError("Expected old, clean, current, queries and optional k or query references")
    clean = _rows(data["clean"])
    manifest = Manifest.freeze(data["old"], clean)
    snap = manifest.bind(data["current"])
    metadata = {"query_scope": "AS_SUPPLIED"}
    if require_reference or optional.intersection(data):
        queries, replaced = checked_queries(
            data["queries"], data.get("query_ids"), data.get("clean_queries"), manifest.dimension
        )
        metadata = {"query_scope": "TARGET_TABLE", "replaced_query_indices": replaced}
    else:
        queries = _rows(data["queries"], dim=manifest.dimension)
    results = []
    for q in queries:
        order, reads = snap.query(q, clean.__getitem__, data.get("k", 5))
        results.append(
            dict(ids=[j for _, j in order], scores=[-s for s, _ in order], fetched=reads)
        )
    return dict(
        target="CLEAN",
        mode="EXACT_INTEGER_BOUNDS",
        changed=len(manifest.changes),
        pending=len(snap.pending),
        physical=len(snap.rows),
        results=results,
        **metadata,
    )
