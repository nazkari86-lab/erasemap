"""Exhaust bipartite multigraph layouts of eight summary slots, including isolates."""

from __future__ import annotations

from collections import Counter
from itertools import permutations, product
from math import factorial, prod

from erasemap.pair_archive import DELETIONS, N

PEOPLE = tuple(range(N))
SINGLES = tuple(1 << x for x in PEOPLE)
DROP = tuple(sum(1 << x for x in g) for g in DELETIONS)


def matrices(rows, cols):
    """Generate sorted columns of incidence multiplicities with total exactly N."""
    values = sorted((sum(col), col) for col in product(range(N + 1), repeat=rows) if sum(col) <= N)

    def visit(start, width, budget):
        if not width:
            if budget == 0:
                yield ()
            return
        for j in range(start, len(values)):
            amount, col = values[j]
            if amount * width > budget:
                break
            if width == 1 and amount != budget:
                continue
            for tail in visit(j, width - 1, budget - amount):
                yield (col, *tail)

    yield from visit(0, cols, N)


def edges(matrix):
    k = len(matrix[0])
    return tuple(
        sorted(
            (i, j)
            for j, col in enumerate(matrix, k)
            for i, num in enumerate(col)
            for _ in range(num)
        )
    )


def parts(graph):
    a = [0] * N
    for u, v in graph:
        a[u] |= 1 << v
        a[v] |= 1 << u
    unseen = (1 << N) - 1
    while unseen:
        left = 0
        right = 0
        wave = unseen & -unseen
        while wave:
            left |= wave
            wave = 0
            for i in PEOPLE:
                if (left >> i) & 1:
                    wave |= a[i]
            wave &= ~right
            right |= wave
            wave = 0
            for i in PEOPLE:
                if (right >> i) & 1:
                    wave |= a[i]
            wave &= ~left
        yield tuple(i for i in PEOPLE if left >> i & 1), tuple(i for i in PEOPLE if right >> i & 1)
        unseen &= ~(left | right)


def signature(graph):
    """Canonicalize connected components and count their label symmetries."""
    counts = Counter(graph)

    def matrix(a, b):
        return tuple(tuple(counts[tuple(sorted((u, v)))] for u in a) for v in b)

    codes = []
    autos = 1
    for a, b in parts(graph):
        if not b:
            codes.append((0, 1, ()))
            continue
        if len(a) > len(b):
            a, b = b, a
        options = Counter()
        for left, right in ((a, b), (b, a)) if len(a) == len(b) else ((a, b),):
            for order in permutations(left):
                code = tuple(sorted(matrix(order, right)))
                options[code] += 1
        best = min(options)
        codes.append((len(a), len(b), best))
        autos *= options[best] * prod(factorial(n) for n in Counter(best).values())
    autos *= prod(factorial(n) for n in Counter(codes).values())
    return tuple(sorted(codes)), autos


def layouts():
    seen = set()
    for k in range(1, 5):
        for m in matrices(k, N - k):
            if any(not any(col) for col in zip(*m, strict=True)):
                continue
            graph = edges(m)
            code, autos = signature(graph)
            if code not in seen:
                seen.add(code)
                yield graph, factorial(N) // autos


def expense(graph):
    """Return the sets requiring one permitted owner. The caller guarantees bipartiteness."""
    adj = [0] * N
    for u, v in graph:
        adj[u] |= 1 << v
        adj[v] |= 1 << u
    cuts = [0] * (1 << N)
    for m in range(1, 1 << N):
        one = m & -m
        cuts[m] = cuts[m ^ one] | adj[one.bit_length() - 1]

    def components(excluded):
        left = 255 ^ excluded
        bill = []
        while left:
            step = left & -left
            delta = 0
            group = 0
            while step:
                group |= step
                left ^= step
                delta = step.bit_count() - delta
                step = cuts[step] & left
            if delta:
                bill.append(group)
        return tuple(sorted(bill))

    return [components(d) for d in DROP]


def bills(graph):
    rows = [expense(graph)]
    for e in set(graph):
        if graph.count(e) == 1:
            j = graph.index(e)
            rows.append(expense(graph[:j] + graph[j + 1 :]))
    return tuple(tuple(sorted(set(col))) for col in zip(*rows, strict=True))


def lower(invoice, weights):
    # Each nonbalanced component charges a different owner in the same request.
    w = sorted(weights)
    return sum(sum(w[: max(map(len, choice))]) for choice in invoice)


def preliminary():
    from erasemap.pair_data import public

    count = Counter()
    total = 0
    weights = [public(k).counts for k in ("mhealth", "har")]
    admitted = [[], []]
    for g, n in layouts():
        total += n
        inv = bills(g)
        unit = lower(inv, (1,) * N)
        count[unit] += 1
        for w, short in zip(weights, admitted, strict=True):
            if lower(inv, w) <= 22 * sum(w):
                short.append((unit, n, g))
    print("graphs", sum(count.values()), total, "lowest", sorted(count.items())[:10])
    for short in admitted:
        print("shortlist", len(short), sum(n for _, n, _ in short), sorted(short)[:3])


if __name__ == "__main__":
    preliminary()
