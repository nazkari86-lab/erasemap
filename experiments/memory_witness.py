"""Separate residual costs by direct top-two simulation, without importing a planner."""

from itertools import product


def signatures(r):
    rows = []
    for j in range(r):
        x, y = [0] * (4 * r), [0] * (4 * r)
        x[4 * j : 4 * j + 4] = [5, 7, 9, 9]
        y[4 * j : 4 * j + 4] = [1, 1, 4, 6]
        rows.append((x, y))

    def answers(scores):
        return frozenset(sorted(range(4 * r), key=lambda k: (-scores[k], k))[:2])

    def run(prefix, suffix):
        total = 0
        for x, y in rows:
            goal = answers(x)
            if answers(y) != goal:
                raise ValueError("Endpoint drift")
            state = x[:]
            for i in prefix + suffix:
                state[i] = y[i]
                if answers(state) != goal:
                    total += 1
                    break
        return total

    def order(bits, offset):
        return tuple(4 * j + offset + 2 * (b ^ t) for j, b in enumerate(bits) for t in (0, 1))

    for bits in product((0, 1), repeat=r):
        prefix = order(bits, 1)
        base = run(prefix, ())
        vector = tuple(
            run(prefix, order([int(i == j) for j in range(r)], 0)) - base for i in range(-1, r)
        )
        if base != sum(bits) or vector != (0, *(1 - x for x in bits)):
            raise ValueError("Unexpected price")
        yield vector


if __name__ == "__main__":
    for n in range(1, 7):
        print(n, len(set(signatures(n))), "distinguishable prefixes at one cut")
