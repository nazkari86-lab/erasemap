"""Replaying a sequence requires the current deletion history and the exact slice order."""

from __future__ import annotations

import gzip
import json
from dataclasses import replace
from hashlib import sha256

import pytest

from erasemap.stream_archive import Chain, Unverified, _load
from erasemap.stream_data import Data, load_data
from erasemap.stream_study import _refit, run_stream
from experiments.run_stream import ORACLE, compare, verified, verify_round


@pytest.fixture
def tiny():
    people = tuple(range(1, 21))
    batches = {
        (p, s): ((p % 6, (0.03 * p + 0.01 * s,) * 18),)
        for p in people for s in (1, 2)
    }
    return Data("tiny", "digest", people, batches, batches[1, 1])


def test_freeze_and_partition(tiny):
    with pytest.raises(TypeError):
        tiny.parts[1, 1] = ()
    for invalid in (True, -1, 8):
        with pytest.raises(ValueError):
            tiny.events(invalid)
        with pytest.raises(ValueError):
            tiny.arrivals(invalid)
    for keys in (((4, 1), (4, 1)), ((5, 0),)):
        with pytest.raises(ValueError):
            tiny.routes(keys)
    with pytest.raises(ValueError):
        replace(tiny, owners=(1,))
    with pytest.raises(ValueError):
        load_data("unknown")
    with pytest.raises(ValueError):
        run_stream("har", True, 0)
    real = load_data("har")
    assert len(real.test) == 2947
    assert len(real.parts) == 40 and 30 not in real.owners


def test_signed_rollback_does_not_advance(tiny):
    chain = Chain(tiny, 17, "bounded")
    initial = chain.advance().archive
    current = chain.advance(initial, 1).archive
    head = chain.head
    with pytest.raises(Unverified, match="Rollback"):
        chain.advance(initial, 2)
    for bad in (replace(current, signature=b""), replace(current, manifest=b"{}"), None):
        with pytest.raises(Unverified):
            chain.advance(bad, 2)
    for owner in (1, 100, True, None):
        with pytest.raises(Unverified):
            chain.advance(current, owner)
    assert chain.head == head
    assert chain.advance(current, 2).state
    assert chain.head.deleted == (1, 2)


def test_reordered_and_foreign_checkpoint(tiny):
    chain = Chain(tiny, 17, "all")
    initial = chain.advance().archive
    raw = initial.files[0, 2]
    stamp = sha256(raw).hexdigest()
    route = ((1, 1), (5, 1))
    assert _load(tiny, 17, 0, route, raw, stamp) is not None
    for path in (route[::-1], ((1, 1), (5, 2))):
        assert _load(tiny, 17, 0, path, raw, stamp) is None
    assert _load(tiny, 41, 0, route, raw, stamp) is None
    assert _load(tiny, 17, 1, route, raw, stamp) is None
    assert _load(replace(tiny, digest="other"), 17, 0, route, raw, stamp) is None


@pytest.mark.parametrize("damage", ["missing", "corrupt", "empty"])
def test_rebuild_damaged_prefix(tiny, damage):
    chain = Chain(tiny, 41, "bounded")
    original = chain.advance().archive
    broken, key = chain.fault(original, 17, damage == "corrupt")
    assert key == (0, 4)
    if damage == "empty":
        broken = replace(original, files={})
    recovered = chain.advance(broken, 17)
    assert recovered.prefixes[0] == (0 if damage == "empty" else 2)
    routes = tuple(k for k in tiny.arrivals(0) + tiny.arrivals(1) if k[0] != 17)
    assert recovered.routes == tiny.routes(routes)
    assert recovered.state == _refit(tiny, 41, routes)
    assert len(recovered.archive.files) <= 12


def test_actual_stream_reference():
    truth = json.loads(gzip.decompress(ORACLE.read_bytes()))["cases"][:5]
    data, gap = verified("emg", 17, 0, truth)
    assert gap < 1e-8 and data["passed"]
    n = data["initial_rows"]
    for row in data["rounds"]:
        assert row["accepted"] + row["blocked"] == row["incoming"]
        n += row["accepted"] - row["removed"]
        assert n == row["training_rows"]
        assert all(m["rows"] == 0 and m["routes_match"] for m in row["methods"].values())
        assert all(m["steps"] <= row["steps"] for m in row["methods"].values())
        assert row["methods"]["bounded"]["saved_files"] <= 12
        assert row["methods"]["fault"]["saved_files"] <= 12
        assert row["rollback_rejected"]
    last = data["rounds"][-1]
    assert last["stale"]["rows"] == 480 and last["stale"]["changed"] == 111
    assert last["delayed"]["rows"] == 240 and last["delayed"]["changed"] == 44
    with pytest.raises(ValueError):
        compare(data, {**data, "passed": 1})
    with pytest.raises(ValueError):
        verified("emg", 17, 0, truth[1:])
    first = truth[0]
    info = {k: v for k, v in first.items() if k not in ("weights", "velocity")}
    initial = load_data("emg")
    rows = tuple(k for k in initial.arrivals(0) + initial.arrivals(1) if k[0] != 1)
    states = _refit(initial, 17, rows)
    for changed in (False, 0.5):
        broken = {**first, "velocity": [changed, *first["velocity"][1:]]}
        with pytest.raises(ValueError):
            verify_round(info, states, broken)
