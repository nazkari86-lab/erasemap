"""Offline checks for the disposable Qdrant experiment."""

import json
from copy import deepcopy
from itertools import product

import pytest

from experiments import run_concurrent as bench


def vector(x):
    return (x,) + (0,) * 7


def fake_base(monkeypatch, state, excluded):
    """An exact server that chooses the largest IDs first within every tie."""
    limits = []

    def query_points(conn, payload):
        assert conn == "fake" and payload["params"] == {"exact": True}
        if excluded:
            assert payload["filter"] == {"must_not": [{"has_id": excluded}]}
        else:
            assert "filter" not in payload
        q = payload["query"]
        limits.append(payload["limit"])
        scores = [
            (sum(x * y for x, y in zip(v, q, strict=True)), i)
            for i, v in enumerate(state)
            if i not in excluded
        ]
        hits = sorted(scores, reverse=True)[: limits[-1]]
        return [{"id": i, "score": s} for s, i in hits]

    monkeypatch.setattr(bench, "query_points", query_points)
    return limits


def test_frozen_delta_for_every_partial_write_and_late_query(monkeypatch):
    old = list(map(vector, [90, 3, 4, 2, -10, 9, 1]))
    clean = list(map(vector, [2, 3, 4, 2, 10, 9, 5]))
    source = [list(v) for v in clean]
    delta = bench.Delta.freeze(old, source)
    source[0][0] = 999
    assert delta.ids == (0, 4, 6)
    assert delta.vectors == tuple(clean[i] for i in delta.ids)
    state = old.copy()
    fake_base(monkeypatch, state, delta.ids)
    for flags in product((False, True), repeat=3):
        for i, written in zip(delta.ids, flags, strict=True):
            state[i] = clean[i] if written else old[i]
        for q, k in product(map(vector, [-2, 0, 1]), [1, 3, 5, 7]):
            assert delta.read("fake", q, k) == bench.oracle(clean, q, k)


def test_adaptive_tie_at_cutoff_and_across_partitions(monkeypatch):
    old = [vector(i) for i in range(15)]
    clean = old.copy()
    clean[1] = vector(-5)
    delta = bench.Delta.freeze(old, clean)
    limits = fake_base(monkeypatch, old, (1,))
    assert delta.read("fake", vector(0), 2) == [(0, 0), (0, 1)]
    assert limits == [3, 6, 12, 14]
    limits.clear()
    assert delta.read("fake", vector(1), 2) == [(-14, 14), (-13, 13)]
    assert limits == [3]


def test_all_or_none_changed(monkeypatch):
    old = [vector(1), vector(2)]
    limits = fake_base(monkeypatch, old, ())
    assert bench.Delta.freeze(old, old).read("fake", vector(1), 1) == [(-2, 1)]
    assert limits == [2]
    limits.clear()
    delta = bench.Delta.freeze(old, [vector(5), vector(5)])
    assert delta.read("fake", vector(1), 1) == [(-5, 0)]
    assert limits == []
    with pytest.raises(ValueError, match="Invalid k"):
        delta.read("fake", vector(1), 0)


@pytest.mark.parametrize("returned", [(0, 1), (1, 1), (1,), (1, 3)])
def test_reject_leaked_duplicate_missing_or_unknown_ids(monkeypatch, returned):
    old = list(map(vector, [8, 2, 3]))
    delta = bench.Delta.freeze(old, [vector(1), *old[1:]])
    points = [{"id": i, "score": 1} for i in returned]
    monkeypatch.setattr(bench, "query_points", lambda *_: points)
    with pytest.raises(ValueError, match="base response"):
        delta.read("fake", vector(1), 1)


def test_clickstream_mixed_state_and_saved_witness(monkeypatch):
    old, clean, _, model = bench.tables("click", 161)
    delta = bench.Delta.freeze(old, clean)
    q = bench.quant(model[3712])
    expected = bench.oracle(clean, q)
    assert bench.ids(expected) == bench.ids(bench.oracle(old, q)) == [927, 1214, 2107, 2102, 446]
    state = list(old)
    fake_base(monkeypatch, state, delta.ids)
    fixed = json.loads(bench.RESULT.read_bytes())["deterministic"]
    assert fixed["changed"] == len(delta.ids) == 193
    assert [r["written"] for r in fixed["barriers"]] == [0, 32, 64, 96, 128, 160, 192, 193]
    for row in fixed["barriers"]:
        for i in delta.ids[: row["written"]]:
            state[i] = clean[i]
        raw = bench.ids(bench.oracle(state, q))
        assert raw[-1] == (2375 if row["written"] in (32, 64, 96) else 446)
        assert delta.read("fake", q) == expected
        assert row["witness"] == dict(
            raw=raw, served=bench.ids(expected), clean=bench.ids(expected)
        )


def test_check_ignores_scheduling_but_requires_fresh_overlap_and_correctness():
    saved = json.loads(bench.RESULT.read_bytes())
    fresh = deepcopy(saved)
    fresh["parallel"]["raw"]["ordered_id_errors"] = 0
    fresh["parallel"]["served"]["reads"] += 10
    bench.check(fresh, saved)
    for field, value in (
        ("overlapping_reads", 0),
        ("overlapping_rounds", 1),
        ("fresh_overlaps", 0),
        ("ordered_id_errors", 1),
        ("reads", -1),
    ):
        invalid = deepcopy(fresh)
        invalid["parallel"]["served"][field] = value
        with pytest.raises(ValueError):
            bench.check(invalid, saved)
    fresh["deterministic"]["barriers"][1]["witness"]["raw"][-1] = 446
    with pytest.raises(ValueError, match="Benchmark changed"):
        bench.check(fresh, saved)


def test_container_release_barrier(monkeypatch):
    from scripts import qdrant_container as containers

    results = iter(["container", "container", ""])
    monkeypatch.setattr(containers, "_docker", lambda *_: next(results))
    monkeypatch.setattr(containers, "sleep", lambda *_: None)
    containers._wait_removed("transient")
    times = iter([0, 12])
    monkeypatch.setattr(containers, "monotonic", lambda: next(times))
    monkeypatch.setattr(containers, "_docker", lambda *_: "persistent")
    with pytest.raises(RuntimeError, match="still registered"):
        containers._wait_removed("persistent")
