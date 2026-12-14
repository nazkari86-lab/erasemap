"""Cumulative single-recipient disclosure for an immutable eight-owner table."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from erasemap.pair_archive import Ring, edges
from erasemap.reader_packet import Request
from erasemap.reader_plan import Choice
from erasemap.total_span import pooled, survivors


def union(*parts: Ring) -> Ring:
    return tuple(sorted({i for p in parts for i in p}))


@lru_cache(maxsize=8192)
def visible(order: Ring, files: Ring, raw: Ring) -> Ring:
    """Each component is bipartite, even when the whole 8-cycle is present."""
    links = edges(order)
    known = set(raw)
    while True:
        size = len(known)
        for j in files:
            if known.intersection(links[j]):
                known.update(links[j])
        if size == len(known):
            return tuple(sorted(known))


@dataclass(frozen=True)
class History:
    files: Ring = ()
    raw: Ring = ()
    drop: Ring = ()
    blocked: Ring = ()
    protected: Ring = ()
    cap: int = 8
    totals: tuple[Ring, ...] = ()

    def add(self, req: Request, c: Choice) -> History:
        req.validate(c)
        return History(
            union(self.files, c.files),
            union(self.raw, tuple(i for i, _ in c.raw)),
            union(self.drop, req.drop),
            union(self.blocked, req.blocked),
            union(self.protected, req.drop, req.blocked if req.protect else ()),
            min(self.cap, req.cap),
            self.totals,
        )

    def add_total(self, req: Request) -> History:
        return History(
            self.files,
            self.raw,
            union(self.drop, req.drop),
            union(self.blocked, req.blocked),
            union(self.protected, req.drop, req.blocked if req.protect else ()),
            min(self.cap, req.cap),
            tuple(sorted({*self.totals, survivors(req.drop)})),
        )

    def difference(self, q: Request) -> bool:
        # Imports can be non-nested. The union of all past exclusions need
        # never have occurred in a single release. Verify the deduction.
        extra = set(q.drop).difference(self.drop)
        if not self.drop or len(extra) != 1:
            return False
        return extra.issubset(self.add_total(q).seen(q.order))

    def seen(self, order: Ring) -> Ring:
        if self.totals:
            return pooled(order, self.files, self.raw, self.totals)
        return visible(order, self.files, self.raw)


@dataclass(frozen=True)
class Decision:
    status: str
    choice: Choice | None
    before: Ring
    alone: Choice | None
    naive: Ring
    after: Ring
    protected: Ring
    limit: int
    minimum: int | None

    @property
    def point(self) -> tuple[int, int, int] | None:
        c = self.choice
        return (c.cost, len(self.after), len(c.files)) if c else None


@lru_cache(maxsize=4096)
def _options(req: Request) -> tuple[Choice | None, tuple[Choice, ...]]:
    choices = req.tilings()
    if not choices:
        return None, ()
    # v1 selection removes dominated plans and uses a deterministic tie break.
    available = [c for c in choices if len(c.exposed) <= req.cap]
    if not available:
        return None, choices
    return req.selected(), choices


def decide(q: Request, prior: History) -> Decision:
    """Choose fresh, independently sufficient inputs. Never undo earlier rights."""
    alone, tiles = _options(q)
    before = prior.seen(q.order)
    protected = union(prior.protected, q.drop, q.blocked if q.protect else ())
    limit = min(prior.cap, q.cap)
    prohibited = set(protected)
    unavailable = set(prior.blocked)

    def joint(c: Choice) -> Ring:
        files = union(prior.files, c.files)
        raw = union(prior.raw, tuple(i for i, _ in c.raw))
        if prior.totals:
            return pooled(q.order, files, raw, prior.totals)
        return visible(q.order, files, raw)

    naive = joint(alone) if alone else ()
    minimum = None

    def result(status: str, choice: Choice | None = None, after: Ring = ()) -> Decision:
        return Decision(status, choice, before, alone, naive, after, protected, limit, minimum)

    if not set(prior.drop).issubset(q.drop):
        return result("REINSTATE")
    if prohibited.intersection(before) or len(before) > limit:
        return result("ALREADY")
    if prior.difference(q):
        return result("DIFFERENCE")
    if not tiles:
        return result("UNAVAILABLE")
    permitted: list[tuple[int, int, int, bool, Choice, Ring]] = []
    for c in tiles:
        if any(i in unavailable for i, _ in c.raw):
            continue
        combined = joint(c)
        if prohibited.intersection(combined):
            continue
        size = len(combined)
        minimum = size if minimum is None else min(minimum, size)
        if size <= limit:
            permitted.append((c.cost, size, len(c.files), c != alone, c, combined))
    if not permitted:
        return result("PROTECTED" if minimum is None else "LIMIT")
    *_, chosen, after = min(permitted)
    if prior.add(q, chosen).seen(q.order) != after:
        raise ValueError("Exposure accounting failed")
    return result("READY", chosen, after)
