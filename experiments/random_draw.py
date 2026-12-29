"""Predeclared BANKING77 deletion sets and rollback points."""

from hashlib import sha256

ROUND = 6771052
EARLY_ROUND = 6771061
MODES = ("single", "topics", "early")
SEEDS = (13, 37, 71)
POINTS = (*range(0, 481, 32), 504, 536, 568, 600)


def choose(labels, randomness, seed, mode, *, prefix=None):
    if (
        len(labels) != 10003
        or set(labels) != set(range(77))
        or len(randomness) != 64
        or bytes.fromhex(randomness).hex() != randomness
        or seed not in SEEDS
        or mode not in MODES
    ):
        raise ValueError("Unexpected draw parameters")
    allowed = None
    if mode == "early":
        allowed = set(prefix or ())
        if len(allowed) != 8033 or not allowed <= set(range(len(labels))):
            raise ValueError("Expected the complete first block")
    winners = {}
    for i, label in enumerate(labels):
        if allowed is not None and i not in allowed:
            continue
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
