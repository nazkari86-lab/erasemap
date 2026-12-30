"""Independent exhaustive reference for small replica placement cases."""

import sys
from itertools import chain, combinations, product


def _natural(value):
    return type(value) is int and value >= 0


def _case(case):
    required = {"histogram", "zones", "zone_failures", "host_failures"}
    if not isinstance(case, dict) or not required.issubset(case):
        raise ValueError("missing case fields")
    weights = case["histogram"]
    zones = case["zones"]
    f = case["zone_failures"]
    limits = case["host_failures"]
    if not isinstance(weights, list) or not all(map(_natural, weights)) or not any(weights):
        raise ValueError("histogram must contain nonnegative integers with positive sum")
    if not isinstance(zones, list) or not zones:
        raise ValueError("expected at least one zone")
    for zone in zones:
        if not isinstance(zone, list) or not zone or not all(map(_natural, zone)):
            raise ValueError("each zone needs a nonempty list of nonnegative host quotas")
    if not _natural(f):
        raise ValueError("zone_failures must be a nonnegative integer")
    if not isinstance(limits, list) or len(limits) != len(zones) or not all(map(_natural, limits)):
        raise ValueError("host_failures needs one nonnegative integer per zone")
    return weights, zones, f, limits


def _survivors(zones, f, limits):
    """Enumerate surviving host indices in zone order, including the no-loss case."""
    options = []
    start = 0
    for zone, limit in zip(zones, limits, strict=True):
        hosts = range(start, start + len(zone))
        start += len(zone)
        options.append(
            [
                live
                for lost in range(min(limit, len(zone)) + 1)
                for live in combinations(hosts, len(zone) - lost)
            ]
        )

    masks = set()
    for count in range(min(f, len(zones)) + 1):
        for failed in combinations(range(len(zones)), count):
            choices = [((),) if z in failed else live for z, live in enumerate(options)]
            for groups in product(*choices):
                masks.add(tuple(chain.from_iterable(groups)))
    return sorted(masks)


def _score(weights, hosts, masks):
    guarantee = list(range(len(weights)))
    for live in masks:
        available = {i for h in live for i in hosts[h]}
        latest = 0
        for t in range(1, len(weights)):
            if t in available:
                latest = t
            # Each t can have a different worst outage.
            if latest < guarantee[t]:
                guarantee[t] = latest
    return sum(w * i for w, i in zip(weights, guarantee, strict=True))


def evaluate(case: dict, servers: list[list[list[int]]]) -> int:
    """Validate a placement and score it against all allowed simultaneous outages."""
    weights, zones, f, limits = _case(case)
    if not isinstance(servers, list) or len(servers) != len(zones):
        raise ValueError("expected one placement per zone")
    hosts = []
    for zone, quotas in zip(servers, zones, strict=True):
        if not isinstance(zone, list) or len(zone) != len(quotas):
            raise ValueError("expected one placement per host")
        for times, quota in zip(zone, quotas, strict=True):
            if not isinstance(times, list) or len(times) > quota:
                raise ValueError("expected a list within the host quota")
            if any(type(i) is not int or not 1 <= i < len(weights) for i in times):
                raise ValueError("replica times must be integers in 1..T-1")
            if len(set(times)) != len(times):
                raise ValueError("duplicate replica time on a host")
            hosts.append(times)
    return _score(weights, hosts, _survivors(zones, f, limits))


def optimum(case: dict) -> int:
    """Search all full placements. Adding a replica cannot lower any surviving maximum."""
    weights, zones, f, limits = _case(case)
    masks = _survivors(zones, f, limits)
    times = range(1, len(weights))
    choices = [combinations(times, min(b, len(times))) for zone in zones for b in zone]
    return max(_score(weights, hosts, masks) for hosts in product(*choices))


def _self_test():
    case = {
        "histogram": [0, 2, 1],
        "zones": [[1, 1]],
        "zone_failures": 0,
        "host_failures": [1],
    }
    if evaluate(case, [[[1], [2]]]) != 1 or optimum(case) != 3:
        raise AssertionError("time-specific host outage")
    case = {
        "histogram": [0, 0, 0, 1],
        "zones": [[1, 1], [1, 1], [1, 1]],
        "zone_failures": 1,
        "host_failures": [1, 1, 1],
    }
    servers = [[[3], [3]], [[3], [1]], [[3], [2]]]
    if evaluate(case, servers) != 2 or optimum(case) != 3:
        raise AssertionError("simultaneous zone and host outages")
    print("domain_oracle self-test passed")


if __name__ == "__main__":
    if sys.argv[1:] != ["--self-test"]:
        raise SystemExit("usage: domain_oracle.py --self-test")
    _self_test()
