"""Atomic item updates that preserve fixed-query top-k membership."""

from __future__ import annotations

from collections.abc import Sequence
from heapq import heapify, heappop, heappush, nsmallest
from math import isfinite
from typing import TypedDict

Score = int | float
Matrix = Sequence[Sequence[Score]]
Edge = tuple[int, int]


class Schedule(TypedDict):
    groups: list[list[int]]
    edges: list[list[int]]
    included: list[int]
    excluded: list[int]
    vulnerable: list[int]


def _size(values: object) -> int:
    if not isinstance(values, Sequence) or isinstance(values, (str, bytes, bytearray)):
        raise ValueError("Expected a sequence of rows or scores")
    return len(values)


def _keys(row: Sequence[Score], n: int) -> list[tuple[Score, int]]:
    if _size(row) != n:
        raise ValueError("All score rows must have the same width")
    keys = []
    for item, score in enumerate(row):
        if type(score) is not int and not (type(score) is float and isfinite(score)):
            raise ValueError("Scores must be integers or finite floats")
        keys.append((-score, item))
    return keys


def _components(changed: set[int], edges: list[Edge]) -> list[list[int]]:
    """Iterative Kosaraju traversal, including isolated changed items."""
    forward: dict[int, list[int]] = {u: [] for u in changed}
    reverse: dict[int, list[int]] = {u: [] for u in changed}
    for u, v in edges:
        forward[u].append(v)
        reverse[v].append(u)

    seen: set[int] = set()
    finished = []
    for root in sorted(changed):
        if root in seen:
            continue
        seen.add(root)
        stack = [(root, iter(forward[root]))]
        while stack:
            u, children = stack[-1]
            for v in children:
                if v not in seen:
                    seen.add(v)
                    stack.append((v, iter(forward[v])))
                    break
            else:
                finished.append(u)
                stack.pop()

    seen.clear()
    components = []
    for root in reversed(finished):
        if root in seen:
            continue
        seen.add(root)
        pending = [root]
        members = []
        while pending:
            u = pending.pop()
            members.append(u)
            for v in reverse[u]:
                if v not in seen:
                    seen.add(v)
                    pending.append(v)
        components.append(sorted(members))
    return components


def _groups(changed: set[int], edges: list[Edge]) -> list[list[int]]:
    # The smallest member identifies each component and breaks ties among ready groups.
    groups = {group[0]: group for group in _components(changed, edges)}
    owner = {item: key for key, group in groups.items() for item in group}
    after: dict[int, set[int]] = {key: set() for key in groups}
    degree = dict.fromkeys(groups, 0)
    for u, v in edges:
        a, b = owner[u], owner[v]
        if a != b and b not in after[a]:
            after[a].add(b)
            degree[b] += 1

    ready = [key for key in groups if degree[key] == 0]
    heapify(ready)
    ordered = []
    while ready:
        a = heappop(ready)
        ordered.append(groups[a])
        for b in after[a]:
            degree[b] -= 1
            if degree[b] == 0:
                heappush(ready, b)
    return ordered


def schedule(old: Matrix, clean: Matrix, k: int = 5) -> Schedule:
    """Plan one switch per changed column of two nonempty, equal-shaped score matrices.

    Each row is a fixed query. Higher scores win, then lower item IDs. Include
    queries with identical endpoint top-k sets, regardless of internal order.
    Vulnerable queries contribute at least one edge [u, v] requiring u to switch
    no later than v. Publish each group atomically in the returned order.
    Excluded queries contribute changed items but impose no constraints.
    """
    if not _size(old) or len(old) != _size(clean):
        raise ValueError("Expected the same positive number of queries")
    n = _size(old[0])
    if type(k) is not int or not 1 <= k <= n:
        raise ValueError("k must be an integer between 1 and the number of items")

    changed: set[int] = set()
    edges: set[Edge] = set()
    included = []
    excluded = []
    vulnerable = []
    for query, (before, target) in enumerate(zip(old, clean, strict=True)):
        a, b = _keys(before, n), _keys(target, n)
        updates = {i for i in range(n) if a[i] != b[i]}
        changed.update(updates)
        leaders = {i for _, i in nsmallest(k, a)}
        if leaders != {i for _, i in nsmallest(k, b)}:
            excluded.append(query)
            continue
        included.append(query)

        # Both endpoints rank i ahead of j, so only two mixed states can fail.
        # An unchanged item cannot participate in either inversion.
        required: set[Edge] = set()
        for j in updates - leaders:
            for i in leaders:
                if a[j] < b[i]:
                    required.add((j, i))
                if b[j] < a[i]:
                    required.add((i, j))
        if required:
            vulnerable.append(query)
            edges.update(required)

    ordered_edges = sorted(edges)
    return {
        "groups": _groups(changed, ordered_edges),
        "edges": [list(edge) for edge in ordered_edges],
        "included": included,
        "excluded": excluded,
        "vulnerable": vulnerable,
    }


def recommend(
    plan: Schedule,
    *,
    complete: bool = False,
    atomic_limit: int = 1,
    shadow: bool = False,
    exact: bool = True,
    consistent: bool = True,
) -> dict:
    """Conservative policy for a caller that requires a stable transition.

    'complete' declares coverage of the intended workload. A shadow deployment
    assumes a prevalidated snapshot and atomic routing, including its query model.
    This does not perform writes, prove coverage or certify erasure.
    """
    if type(atomic_limit) is not int or atomic_limit < 1:
        raise ValueError("atomic_limit must be a positive integer")
    if any(type(v) is not bool for v in (complete, shadow, exact, consistent)):
        raise ValueError("Capabilities must be boolean")
    largest = max(map(len, plan["groups"]), default=0)
    reasons = []
    if not consistent:
        reasons.append("unverified_versions")
    if not complete or not plan["included"]:
        reasons.append("incomplete_queries")
    if not exact:
        reasons.append("approximate_ranking")
    if plan["excluded"]:
        reasons.append("endpoint_change")
    if largest > atomic_limit:
        reasons.append("atomic_limit")
    mode = "ORDERED"
    if reasons:
        mode = "SWITCH" if consistent and shadow else "STOP"
    return dict(mode=mode, reasons=reasons, required_atomic_size=largest)
