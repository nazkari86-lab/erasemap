"""Serve the clean generation while any subset of its physical writes is pending."""

from dataclasses import dataclass
from heapq import nsmallest
from itertools import pairwise

from erasemap.robust import _dot, _vector


def _rows(rows, n=None, dim=None):
    if (
        not isinstance(rows, (list, tuple))
        or not rows
        or (n is not None and len(rows) != n)
        or not isinstance(rows[0], (tuple, list))
    ):
        raise ValueError("Expected equal nonempty catalogues")
    width = dim if dim is not None else len(rows[0])
    return tuple(_vector(x, width) for x in rows)


@dataclass(frozen=True)
class Overlay:
    """One immutable logical snapshot. Versions are restricted to replacements at stable IDs."""

    n: int
    dimension: int
    patches: tuple[tuple[int, tuple[int, ...]], ...]
    fixed: tuple[tuple[int, tuple[int, ...]], ...]

    @classmethod
    def freeze(cls, old, clean):
        u = _rows(old)
        v = _rows(clean, len(u), len(u[0]))
        fixed = []
        changes = []
        for j, (a, b) in enumerate(zip(u, v, strict=True)):
            (changes if a != b else fixed).append((j, b))
        return cls(len(u), len(u[0]), tuple(changes), tuple(fixed))

    def bind(self, physical):
        rows = _rows(physical, self.n, self.dimension)
        if any(rows[j] != v for j, v in self.fixed):
            raise ValueError("Unchanged region drifted; stop and rebuild this generation")
        return Reader(self, rows)


def prefix_merge(prefix, patches, n, k, *, deleted=()):
    """Input is a trusted complete ordered prefix of a SINGLE exact base query.

    Keys are (-score, id). Suppress ALL patched keys, even if already physically written.
    deleted is the complete tombstone set for this generation. No ID can
    simultaneously be deleted and replaced. A restored copy can still contain it.
    A None result means fetch a longer prefix from the same snapshot, or restart.
    """
    if type(k) is not int or type(n) is not int or not 1 <= k <= n:
        raise ValueError("Invalid size or k")
    if not isinstance(deleted, (list, tuple, set, frozenset)) or any(
        type(i) is not int or not 0 <= i < n for i in deleted
    ):
        raise ValueError("Malformed tombstones")
    used = set(deleted)
    if len(used) != len(deleted) or n - len(used) < k:
        raise ValueError("Duplicate deletion or not enough live items")
    for rows in (patches, prefix):
        seen = set()
        for score, j in rows:
            if type(score) is not int or type(j) is not int or not 0 <= j < n or j in seen:
                raise ValueError("Malformed scores or duplicate IDs")
            seen.add(j)
        if rows is patches:
            if not used.isdisjoint(seen):
                raise ValueError("A deleted ID cannot have a replacement")
            used.update(seen)
    if any(a >= b for a, b in pairwise(prefix)):
        raise ValueError("Expected deterministic ordered prefix")
    known = list(patches) + [entry for entry in prefix if entry[1] not in used]
    if len(known) < k:
        return None
    result = nsmallest(k, known)
    if len(known) == n - len(deleted) or (prefix and result[-1] <= prefix[-1]):
        return result
    return None


@dataclass(frozen=True)
class Reader:
    view: Overlay
    snapshot: tuple[tuple[int, ...], ...]

    def query(self, q, k=5):
        q = _vector(q, self.view.dimension)
        n = self.view.n
        if type(k) is not int or not 1 <= k <= n:
            raise ValueError("Invalid k")
        replacements = [(-_dot(q, v), j) for j, v in self.view.patches]
        if len(replacements) == n:
            return nsmallest(k, replacements), 0
        # The CLI emulates an exact ranked provider. Sorting here is not an index speedup.
        order = sorted((-_dot(q, v), j) for j, v in enumerate(self.snapshot))
        width = k
        bound = min(n, k + len(replacements))
        while True:
            answer = prefix_merge(order[:width], replacements, n, k)
            if answer is not None:
                return answer, width
            if width >= bound:
                raise ValueError("Provider violated the prefix bound")
            width = min(2 * width, bound)


def resolve(data):
    required = {"old", "clean", "current", "queries"}
    if not isinstance(data, dict) or not required <= data.keys() <= required | {"k"}:
        raise ValueError("Expected old, clean, current, queries and optional k")
    view = Overlay.freeze(data["old"], data["clean"])
    reader = view.bind(data["current"])
    results = []
    for q in _rows(data["queries"], dim=view.dimension):
        order, width = reader.query(q, data.get("k", 5))
        results.append(
            dict(ids=[j for _, j in order], scores=[-score for score, _ in order], read=width)
        )
    return dict(
        target="CLEAN", mode="EXACT_INTEGER_DOT", changed=len(view.patches), results=results
    )
