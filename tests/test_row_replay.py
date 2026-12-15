from itertools import product
from random import Random

import pytest

from erasemap.row_replay import execute, layout, plan
from scripts.verify_row_oracle import minimum


def test_tiny_replay():
    rng = Random(941)
    for _ in range(2048):
        events = tuple(
            tuple(rng.sample(range(5), rng.randrange(1, 4))) for _ in range(rng.randrange(1, 8))
        )
        removed = frozenset(i for i in range(len(events)) if rng.random() < 0.3)
        keys = frozenset(k for k in product(range(len(events)), range(5)) if rng.random() < 0.35)
        spec = plan(events, removed, keys)
        assert len(spec.replay) == minimum(events, removed, keys)
        original = {r: str(r) for rows in events for r in rows}
        expected = original.copy()
        saved = {}

        def update(i, values, events=events):
            return tuple((i, r, values) for r in events[i])

        for i, rows in enumerate(events):
            for now in [original] if i in removed else [original, expected]:
                now.update(zip(rows, update(i, tuple(now[r] for r in rows)), strict=True))
            for r in original:
                if (i, r) in keys:
                    saved[i, r] = original[r]
        actual = execute(events, spec, str, update, saved.__getitem__)
        assert actual == expected
        assert not set(spec.replay) & removed
        assert spec.reads <= keys


def test_no_invalid_reads():
    events = ((1, 2), (3, 4), (2, 3), (1, 3), (0, 4))
    p = plan(events, frozenset([0]), layout(events, 1))
    assert p.replay == p.affected == (2, 3)
    assert p.reads == {(1, 3), (4, 4), (4, 0)}
    for bad in [((1, 1),), ((-1,),), ((True,),)]:
        with pytest.raises(ValueError):
            plan(bad, frozenset(), frozenset())
    with pytest.raises(ValueError):
        plan(events, frozenset([5]), frozenset())
    with pytest.raises(ValueError):
        plan(events, frozenset(), frozenset([(-1, 0)]))
    with pytest.raises(ValueError):
        layout(events, -1)


def test_missing_corrupt_and_counter():
    from dataclasses import replace

    from erasemap.basket import bank, digest, global_clock_counterexample, load, restore

    src = "retail"
    data = load(src)
    original = bank(src)
    expected, spec = restore(data, 317, original, 1)
    row = next(iter(spec.reads))
    damaged = original.records.copy()
    damaged.pop(row)
    fallback, _ = restore(data, 317, replace(original, records=damaged), 1)
    assert digest(fallback) == digest(expected)
    damaged[row] = bytes(200)
    with pytest.raises(ValueError):
        restore(data, 317, replace(original, records=damaged), 1)
    with pytest.raises(ValueError):
        restore(load("click"), 317, original, 1)
    with pytest.raises(ValueError):
        restore(data, 444, original, 1)
    assert global_clock_counterexample()


def test_restore_from_all_storage_layouts():
    from erasemap.basket import run_basket

    for source, who in (("click", 201), ("retail", 317)):
        reports = [run_basket(source, who, stride) for stride in (1, 4, 0)]
        assert len({r["after"] for r in reports}) == 1
        for r in reports:
            assert r["reference"] == r["restored"]
            assert sum(b["replay"] for b in r["history"]) == r["replay"]
            assert r["stale"]["before"] == 0 and not r["stale"]["same_next"]
            assert r["reset"]["before"] == 0 and not r["reset"]["same_next"]
            assert r["stale"]["after"] > 0
        assert reports[0]["replay"] == reports[0]["shared"] < reports[0]["suffix"]
        assert reports[0]["payload"] == 921600
        assert reports[0]["replay"] <= reports[1]["replay"] <= reports[2]["replay"]
    assert reports[0]["stale"]["flips"] == 1
    for fields in (("click", -1, 1), ("retail", 434, 1), ("bad", 1, 0), ("click", 1, 2)):
        with pytest.raises(ValueError):
            run_basket(*fields)


def test_indexed_skips_dirty_reads_and_preserves_fallback(monkeypatch):
    from dataclasses import replace

    from erasemap import basket
    from erasemap.row_replay import RowIndex

    rng = Random(913)
    for _ in range(2000):
        events = tuple(
            tuple(rng.sample(range(8), rng.randrange(1, 5))) for _ in range(rng.randrange(1, 16))
        )
        deleted = frozenset(i for i in range(len(events)) if rng.random() < 0.35)
        start, replay = RowIndex.compile(events).select(deleted)
        actual = {(i, r) for r, i in start.items() if i >= 0}
        generic = plan(events, deleted, layout(events, 1))
        assert replay == generic.replay and actual == generic.reads
    original = basket.bank("retail")
    data = basket.load("retail")
    spec = plan(data.train, data.remove(317), layout(data.train, 1))
    missing = next(iter(spec.reads))
    trimmed = original.records.copy()
    trimmed.pop(missing)
    monkeypatch.setattr(basket, "bank", lambda _: replace(original, records=trimmed))
    result = basket.run_basket("retail", 317)
    assert result["restored"] == result["reference"]
    trimmed[missing] = bytes(200)
    with pytest.raises(ValueError, match="Invalid checkpoint"):
        basket.run_basket("retail", 317)
    with pytest.raises(ValueError):
        RowIndex.compile(((0, 0),))
    with pytest.raises(ValueError):
        RowIndex.compile(events).select(frozenset([-1]))


def test_frozen_digest_independent_of_builtin_sum():
    from erasemap.basket import run_basket, score

    assert score((1e16, 1.0, -1e16), (1.0, 1.0, 1.0), (0.0, 0.0, 0.0)) == 0.0
    assert (
        run_basket("retail", 317)["reference"]
        == "3eaee848691064ecce66d4a9595a5683d57194f28d303414f2acee4e2269189c"
    )
