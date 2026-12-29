"""Predeclared BANKING77 deletion sets and rollback points."""

from hashlib import sha256

ROUND = 6771052
MODES = ("single", "topics")
SEEDS = (13, 37, 71)
POINTS = (*range(0, 481, 32), 504, 536, 568, 600)


def choose(labels, randomness, seed, mode):
    if (
        len(labels) != 10003
        or set(labels) != set(range(77))
        or len(randomness) != 64
        or bytes.fromhex(randomness).hex() != randomness
        or seed not in SEEDS
        or mode not in MODES
    ):
        raise ValueError("Unexpected draw parameters")
    winners = {}
    for i, label in enumerate(labels):
        key = label if mode == "topics" else 0
        token = f"random77/{randomness}/{seed}/{mode}/{i}"
        value = (sha256(token.encode("ascii")).digest(), i)
        if key not in winners or value < winners[key]:
            winners[key] = value
    return [winners[key][1] for key in sorted(winners)]


def rollback(whole, drop):
    hits = [n for n, batch in enumerate(whole) if drop.intersection(batch)]
    if not hits or not drop <= {j for batch in whole for j in batch}:
        raise ValueError("Absent deletion")
    return min(hits), max(n for n in POINTS if n <= min(hits))
