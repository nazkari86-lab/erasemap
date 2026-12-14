"""Exhaustive rational-span oracle for repeated additive recovery, 3 to 8 owners."""

import sys
from functools import cache
from itertools import combinations


def _mask(indices):
    bits = 0
    for i in indices:
        bits |= 1 << i
    return bits


def _vector(n, bits):
    return tuple((bits >> i) & 1 for i in range(n))


@cache
def _rows(n):
    # Coordinates follow cycle order. Low packet bits select files, high bits select units.
    units = tuple(1 << i for i in range(n))
    pairs = tuple(units[i] | units[(i + 1) % n] for i in range(n))
    return tuple((1 << i, support, _vector(n, support)) for i, support in enumerate(pairs + units))


def _reduce(row, basis):
    # Fraction-free elimination over Q. Multiplying by a nonzero pivot preserves
    # the zero-residual test even when the elimination coefficient is fractional.
    for col, pivot in basis:
        scale, coeff = pivot[col], row[col]
        if coeff:
            row = tuple(scale * x - coeff * y for x, y in zip(row, pivot, strict=True))
    return row


def _basis(n, packet):
    basis = []
    for bit, _, row in _rows(n):
        if packet & bit:
            residual = _reduce(row, basis)
            for col, value in enumerate(residual):
                if value:
                    basis.append((col, residual))
                    break
    return basis


@cache
def _exposed(n, packet):
    basis = _basis(n, packet)
    return _mask(i for i in range(n) if not any(_reduce(_vector(n, 1 << i), basis)))


@cache
def _packets(n, survivors):
    """Enumerate inclusion-minimal recoveries before filtering losses and blocks."""
    target = _vector(n, survivors)
    eligible = [(bit, s) for bit, s, _ in _rows(n) if not s & ~survivors]
    minimal = []
    # A minimal spanning packet is independent and has at most one row per dimension.
    for size in range(survivors.bit_count() + 1):
        for choice in combinations(eligible, size):
            packet = covered = 0
            for bit, support in choice:
                packet |= bit
                covered |= support
            if covered != survivors or any(packet & m == m for m in minimal):
                continue
            if not any(_reduce(target, _basis(n, packet))):
                # Supersets cannot lower any cost or remove an exposure.
                minimal.append(packet)
    packets = []
    for packet in minimal:
        raw = tuple(i for i in range(n) if (packet >> n) & (1 << i))
        files = (packet & ((1 << n) - 1)).bit_count()
        packets.append((packet, raw, files))
    return tuple(packets)


def best(order, counts, drop, lost, blocked, prior_files, prior_raw, protected, cap):
    """Return the least (new raw rows, cumulative exposed owners, new files), or None."""
    n = len(order)

    def owners(indices):
        return _mask(order.index(i) for i in indices)

    prior = _mask(prior_files) | (owners(prior_raw) << n)
    forbidden = owners(protected)
    before = _exposed(n, prior)
    if before & forbidden or before.bit_count() > cap:
        return None

    survivors = ((1 << n) - 1) & ~owners(drop)
    unavailable = _mask(lost) | ((owners(blocked) | forbidden) << n)
    answer = None
    for packet, raw, files in _packets(n, survivors):
        if packet & unavailable:
            continue
        cost = sum(counts[order[i]] for i in raw)
        lower = (before | (packet >> n)).bit_count()
        if lower > cap or (answer is not None and (cost, lower, files) >= answer):
            continue
        exposed = _exposed(n, prior | packet)
        if exposed & forbidden or exposed.bit_count() > cap:
            continue
        point = cost, exposed.bit_count(), files
        if answer is None or point < answer:
            answer = point
    return answer


def _self_test():
    order, counts = (0, 1, 2, 3), (3, 1, 3, 5)
    assert best(order, counts, (3,), (), (), (0,), (2,), (), 1) == (3, 1, 1)
    assert best(order, counts, (3,), (0,), (), (0,), (2,), (), 1) is None
    # Subtract unit 1 from the two pair sums. Blocking it leaves a raw-cost tie.
    assert best(order, counts, (3,), (), (), (), (2,), (), 4) == (1, 3, 2)
    assert best(order, counts, (3,), (), (1,), (), (2,), (), 4) == (3, 1, 1)
    # Protect dropped owners against both prior and newly combined disclosures.
    assert best(order, counts, (2, 3), (), (), (3,), (0,), (3,), 4) is None
    assert best(order, counts, (2, 3), (), (), (3,), (1,), (3,), 4) is None
    # A prior file cannot substitute for a missing new observation.
    assert best(order, counts, (2, 3), (0,), (0, 1), (0,), (), (), 4) is None
    # Wraparound slot and permuted owner costs.
    assert best((1, 3, 0, 2), counts, (3,), (2,), (), (), (), (), 1) == (3, 1, 1)
    # The three prior pair rows have determinant two and expose every owner over Q.
    triple = (0, 1, 2)
    assert best(triple, (1, 1, 1), (2,), (), (), triple, (), (), 3) == (0, 3, 1)
    assert best(triple, (1, 1, 1), (2,), (), (), triple, (), (), 2) is None
    print("verify_pool_choice self-test passed")


if __name__ == "__main__":
    if sys.argv[1:] != ["--self-test"]:
        raise SystemExit("usage: verify_pool_choice.py --self-test")
    _self_test()
