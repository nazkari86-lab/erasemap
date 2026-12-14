"""Two independent checks: rational span and a labeled bipartite count recurrence."""

from fractions import Fraction
from functools import cache
from itertools import combinations
from math import comb


@cache
def colored(n, m):
    # A coloring of a bipartite graph is ordered. Parallel edges are indistinguishable.
    if not m:
        return 2**n
    return sum(comb(n, i) * comb(i * (n - i) + m - 1, m) for i in range(1, n))


@cache
def connected(n, m):
    # Split at the component incident to a specific vertex. Exactly two colorings there.
    value = colored(n, m) - sum(
        comb(n - 1, i - 1) * 2 * connected(i, j) * colored(n - i, m - j)
        for i in range(1, n)
        for j in range(m + 1)
    )
    if value < 0 or value % 2:
        raise ValueError("Invalid graph count")
    return value // 2


@cache
def count(n, m):
    if n == 0:
        return int(m == 0)
    return sum(
        comb(n - 1, i - 1) * connected(i, j) * count(n - i, m - j)
        for i in range(1, n + 1)
        for j in range(m + 1)
    )


def reduce_row(row, basis):
    r = list(map(Fraction, row))
    for pivot, vector in basis:
        if r[pivot]:
            a = r[pivot]
            r = [x - a * y for x, y in zip(r, vector, strict=True)]
    return tuple(r)


def span(rows):
    basis = []
    for row in rows:
        reduced = reduce_row(row, basis)
        if any(reduced):
            p = next(i for i, x in enumerate(reduced) if x)
            basis.append((p, tuple(q / reduced[p] for q in reduced)))
    return basis


def vector(people):
    return tuple(int(i in people) for i in range(8))


def isolated(graph):
    matrix = span(vector(edge) for edge in graph)
    return [i for i in range(8) if not any(reduce_row(vector([i]), matrix))]


@cache
def possible(remaining, graph):
    basis = span(vector(e) for e in graph)
    target = reduce_row(vector(remaining), basis)
    # Inclusion-minimal surviving subsets of raw blocks that span the residual.
    if not any(target):
        return ((),)
    candidates = []
    projected = {i: reduce_row(vector([i]), basis) for i in remaining}
    for size in range(1, len(remaining) + 1):
        for owners in combinations(remaining, size):
            if any(set(c) <= set(owners) for c in candidates):
                continue
            if not any(reduce_row(target, span(projected[i] for i in owners))):
                candidates.append(owners)
    return tuple(candidates)


def minimum(remaining, graph, weights):
    return min(sum(weights[i] for i in owners) for owners in possible(remaining, graph))
