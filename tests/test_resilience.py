"""Storage budgets include parity. Only authenticated, still-eligible states may resume."""

from __future__ import annotations

import json
from dataclasses import replace
from hashlib import sha256
from itertools import combinations

import pytest

from erasemap.resilience_study import run_resilience
from erasemap.resilient_replay import PACK, PARITY, Resilient, parity
from erasemap.stream_archive import Unverified
from erasemap.stream_data import Data, load_data
from erasemap.stream_layout import POLICIES, place, select
from erasemap.stream_study import _refit
from experiments.resilience_cost import BRUTE, extra_orders, simulate, validate_initial
from experiments.run_continuation import compare, read_json


@pytest.fixture
def tiny():
    owners = tuple(range(1, 21))
    parts = {(p, s): ((p % 6, (p * 0.012 + s * 0.1,) * 18),) for p in owners for s in (1, 2)}
    return Data("small", "fixture", owners, parts, parts[1, 1])


@pytest.mark.parametrize("name,checked", [("emg", 263950), ("har", 39203)])
def test_initial_exhaustive(name, checked):
    data = load_data(name)
    assert validate_initial(data, read_json(BRUTE)[name]) == checked
    orders = list(extra_orders(data))
    assert len(set(orders)) == 128
    assert not set(orders).intersection(data.events(i) for i in range(8))


def test_gapped_available_positions_and_repeated_person():
    paths = (((1, 1), (3, 1), (5, 1), (7, 1), (3, 2)), ((2, 1), (4, 1), (2, 2)))
    costs = {b: b[0] + b[1] for path in paths for b in path}
    chosen = [(0, 1), (0, 3), (0, 4), (1, 1)]
    for robust in [True, False]:
        plans = select(paths, costs, set(chosen), robust)
        for b, plan in plans.items():
            options = []
            for subset in combinations(chosen, b):
                saved = second = 0
                for s, path in enumerate(paths):
                    for i, block in enumerate(path):
                        if block[1] != 1:
                            continue
                        usable = [0, 0] + [
                            sum(costs[v] for v in path[:pos])
                            for j, pos in subset if j == s and pos <= i
                        ]
                        saved += usable[-1]
                        second += usable[-2]
                options.append((-second if robust else 0, -saved, subset))
            assert plan.rank(robust) == min(options)
    with pytest.raises(ValueError):
        select(paths, costs, {(1, 3)}, False)
    with pytest.raises(ValueError):
        select((((3, 2), (3, 1)),), costs, set(), True)
    with pytest.raises(ValueError):
        place(paths, costs, set(), "unknown")


def test_every_missing_or_corrupt_blob(tiny):
    chain = Resilient(tiny, 17, "planned_xor")
    initial = chain.advance()
    head = chain.head
    clean = chain.advance(initial.archive, 17)
    assert len(initial.archive.files) == 12 and PACK.size == 4896
    assert all(len(b) == PACK.size for b in initial.archive.files.values())
    for key in initial.archive.files:
        for corrupt in (True, False):
            chain.head = head
            damaged = initial.archive.damage(key, corrupt)
            result = chain.advance(damaged, 17)
            assert result.state == clean.state and result.work == clean.work
            assert result.archive.files == clean.archive.files
            s, k = key
            invalid = key == PARITY or (17, 1) in initial.routes[s][:k]
            expected = None if invalid else key
            assert result.recovery.repaired == expected
            assert result.recovery.parity_reads == (0 if invalid else 11)
            assert PARITY not in result.recovery.payloads
    with pytest.raises(ValueError):
        parity([b"wrong-size"])


def test_two_losses_and_incomplete_inventory(tiny):
    chain = Resilient(tiny, 17, "planned_xor")
    initial = chain.advance()
    head = chain.head
    good = chain.advance(initial.archive, 17)
    damaged, key = initial.fault(17, corrupt=False)
    for bad in (damaged.damage(PARITY, True), replace(damaged, files={})):
        chain.head = head
        restored = chain.advance(bad, 17)
        assert restored.recovery.repaired is None and key not in restored.recovery.payloads
        assert restored.state == good.state
        assert restored.work > good.work
    assert good.state == _refit(
        tiny, 17, tuple(b for b in tiny.arrivals(0) + tiny.arrivals(1) if b[0] != 17)
    )


def test_untrusted_or_previous_chain_stops(tiny):
    chain = Resilient(tiny, 17, "planned_xor")
    first = chain.advance().archive
    second = chain.advance(first, 9).archive
    saved = chain.head
    changed = second.damage((0, 5), True)
    meta = json.loads(changed.manifest)
    for item in meta["inventory"]:
        if item[:2] == [0, 5]:
            item[-1] = sha256(changed.files[0, 5]).hexdigest()
    rehashed = replace(changed, manifest=json.dumps(meta).encode())
    foreign = Resilient(tiny, 17, "planned_xor").advance().archive
    for bad in (first, foreign, rehashed, replace(second, signature=b""), None):
        with pytest.raises(Unverified):
            chain.advance(bad, 1)
        assert chain.head == saved
    for p in (True, 9, 90):
        with pytest.raises(Unverified):
            chain.advance(second, p)
    chain.policy = "robust"
    with pytest.raises(Unverified, match="context"):
        chain.advance(second, 1)
    assert chain.head == saved


def test_mixed_sequence_and_cost_oracle(tiny, monkeypatch):
    monkeypatch.setattr("erasemap.resilience_study.load_data", lambda name: tiny)
    data = run_resilience("small", 83, 3)
    assert data["passed"] and len(data["rounds"]) == 5
    for policy in POLICIES:
        for fault in (False, True):
            name = policy + ("_fault" if fault else "")
            trace = simulate(tiny, tiny.events(3), policy, fault)
            for row, expected in zip(data["rounds"], trace, strict=True):
                got = row["methods"][name]
                compare(expected, {k: got[k] for k in expected})
                assert got["steps"] <= row["steps"] and got["payload_bytes"] <= 12 * PACK.size
        mask = (True, False, False, True, True)
        chain = Resilient(tiny, 83, policy)
        old = chain.advance()
        seq = tiny.events(5)
        trace = simulate(tiny, seq, policy, mask)
        for requested, broken, item in zip(seq, mask, trace, strict=True):
            past = old.fault(requested, True)[0] if broken else old.archive
            old = chain.advance(past, requested)
            assert old.work == item["steps"]
            assert list(old.start) == item["start"]
    with pytest.raises(ValueError):
        run_resilience("small", True, 0)
    with pytest.raises(ValueError):
        Resilient(tiny, 17, "other")
