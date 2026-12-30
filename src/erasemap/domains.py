"""Exact rollback for simultaneous zone and per-zone host outages.

The initial model at step zero lives outside the failure tree. A request at
t may only use a checkpoint after at most t completed training blocks.
"""

from erasemap.rollback import capacity, optimal


def _quotas(zones, zone_failures, host_failures):
    if not isinstance(zones, (list, tuple)) or not isinstance(host_failures, (list, tuple)):
        raise ValueError("Expected zones and host_failures arrays")
    local = [capacity(b, f) for b, f in zip(zones, host_failures, strict=True)]
    return local, capacity(local, zone_failures)


def _spread(points, quotas, failures):
    """Rotate through all points, never repeating a point on one child."""
    out = [[] for _ in quotas]
    if points:
        size = len(points)
        need = size * (failures + 1)
        offset = 0
        for child, quota in zip(out, quotas, strict=True):
            for _ in range(min(quota, size, need - offset)):
                child.append(points[offset % size])
                offset += 1
        if offset != need:
            raise ValueError("Insufficient capacity")
    return out


def _place(points, local, zones, zone_failures, host_failures):
    batches = _spread(points, local, zone_failures)
    return [
        _spread(batch, slots, f)
        for batch, slots, f in zip(batches, zones, host_failures, strict=True)
    ]


def plan(histogram, zones, zone_failures, host_failures):
    """Maximize guaranteed skipped blocks, weighted by the request histogram."""
    local, limit = _quotas(zones, zone_failures, host_failures)
    saved, points = optimal(histogram, limit)
    return dict(
        capacity=limit,
        zone_capacity=local,
        points=points,
        servers=_place(points, local, zones, zone_failures, host_failures),
        saved=saved,
        replay=len(histogram) * sum(histogram) - saved,
        weight=sum(histogram),
    )


def windows(intervals, zones, zone_failures, host_failures):
    """Cover every mandatory closed window or give a disjoint obstruction."""
    local, limit = _quotas(zones, zone_failures, host_failures)
    if not isinstance(intervals, (list, tuple)) or any(
        not isinstance(pair, (list, tuple))
        or len(pair) != 2
        or any(type(t) is not int for t in pair)
        or not 1 <= pair[0] <= pair[1]
        for pair in intervals
    ):
        raise ValueError("Expected positive integer windows [lo, hi]")
    points, witness = [], []
    for lo, hi in sorted(intervals, key=lambda p: p[1]):
        if not points or lo > points[-1]:
            points.append(hi)
            witness.append([lo, hi])
    feasible = len(points) <= limit
    return dict(
        feasible=feasible,
        capacity=limit,
        required=len(points),
        disjoint=witness,
        points=points if feasible else None,
        servers=_place(points, local, zones, zone_failures, host_failures) if feasible else None,
    )


def _thin(rows, quotas, failures):
    """Simultaneously hit every interval surviving this level."""
    if failures >= len(quotas):
        return []
    order = sorted(range(len(quotas)), key=quotas.__getitem__, reverse=True)
    left = sum(quotas)
    best, skip = left // (failures + 1), 0
    for j in range(1, failures + 1):
        left -= quotas[order[j - 1]]
        bound = left // (failures + 1 - j)
        if bound < best:
            best, skip = bound, j
    stride = failures + 1 - skip
    merged = sorted(t for i in order[skip:] for t in rows[i])
    return sorted(set(merged[stride - 1 :: stride]))


def compress(servers, zones, zone_failures, host_failures):
    """Convert an arbitrary layout to at most M dominating logical points.

    The returned list is a certificate, not a map of live replicas. Redeploy
    with the cyclic construction before depending on the new points.
    """
    local, _ = _quotas(zones, zone_failures, host_failures)
    if not isinstance(servers, (list, tuple)):
        raise ValueError("Invalid layout")
    rows = []
    for zone, slots, f in zip(servers, zones, host_failures, strict=True):
        if not isinstance(zone, (list, tuple)):
            raise ValueError("Invalid zone")
        for host, quota in zip(zone, slots, strict=True):
            if (
                not isinstance(host, (list, tuple))
                or len(host) > quota
                or any(type(t) is not int or t < 1 for t in host)
                or len(set(host)) != len(host)
            ):
                raise ValueError("Invalid host layout")
        rows.append(_thin(zone, slots, f))
    return _thin(rows, local, zone_failures)


def read_before(servers, cutoff, read, digests):
    """Try the latest eligible copies first. digests must be trusted per run.

    read(zone, host, step) returns raw bytes or raises OSError. Never
    deserialize unverified bytes. (0, None) means restart from scratch.
    """
    from hashlib import sha256

    if type(cutoff) is not int or cutoff < 0:
        raise ValueError("Expected nonnegative cutoff")
    candidates = sorted(
        (-t, z, h)
        for z, hosts in enumerate(servers)
        for h, row in enumerate(hosts)
        for t in row
        if 0 < t <= cutoff
    )
    for neg, z, h in candidates:
        t = -neg
        if t not in digests:
            continue
        try:
            raw = read(z, h, t)
        except OSError:
            continue
        if type(raw) is bytes and sha256(raw).hexdigest() == digests[t]:
            return t, raw
    return 0, None
