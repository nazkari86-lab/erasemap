"""The full-state decision and the finite tests have different guarantees."""

import gzip
import json
from dataclasses import replace
from math import inf, nan

import pytest

from erasemap.adam_study import Adam, AdamStudy, Prefix, run_adam
from experiments.run_adam import ORACLE, verify_one


def test_checkpoint_and_malformed_states():
    state = Adam.initial(17, 0)
    saved = Prefix.capture("first", state)
    assert saved.read("first") == state
    with pytest.raises(ValueError, match="context"):
        saved.read("second")
    with pytest.raises(ValueError, match="digest"):
        replace(saved, body=saved.body + b" ").read("first")
    for fields in (
        dict(steps=True),
        dict(steps=-1),
        dict(weights=()),
        dict(first=(nan, *state.first[1:])),
        dict(second=(-0.1, *state.second[1:])),
        dict(weights=(inf, *state.weights[1:])),
    ):
        with pytest.raises(ValueError):
            replace(state, **fields)
    for choice in (("har", 42, 1), ("bad", 17, 1), ("emg", 41, True)):
        with pytest.raises(ValueError):
            run_adam(*choice)


def test_last_owner_needs_no_replay_and_still_checks_memory():
    row = run_adam("har", 83, 29)
    assert row["passed"] and row["after_changes"] == row["replay_steps"] == 0
    assert row["prefix_owners"] and not row["replayed_owners"]
    assert not any(row["continued_gap"].values())
    assert row["stale_continued_gap"]["weights"] > row["threshold"]
    cases = row["cases"]
    assert cases["replay"]["exact"] and not cases["replay"]["pair_detected"]
    assert cases["both"]["zero_detected"] and cases["second"]["zero_detected"]
    assert not cases["counter"]["comparable"]
    assert cases["cancel"]["comparable"] and not cases["cancel"]["exact"]
    assert cases["cancel"]["pair_detected"] and not cases["cancel"]["zero_detected"]


def test_full_replay_and_tampered_reference():
    oracle = json.loads(gzip.decompress(ORACLE.read_bytes()))["cases"][0]
    study = AdamStudy(oracle["dataset"], oracle["seed"])
    row, ref = study.run(oracle["owner"])
    assert row["replay_steps"] == row["full_steps"] > 0
    assert row["passed"] and max(verify_one(row, ref, oracle).values()) < 1e-8
    for fields in (
        dict(weights=[0.0] * len(ref.weights)),
        dict(first=[1]),
        dict(second=[nan]),
        dict(labels="bad"),
        dict(probes={}),
        dict(steps=ref.steps + 1),
        dict(probes={**oracle["probes"], "both": [-1.0] * 3}),
        dict(probes={**oracle["probes"], "both": [0.0] * 3}),
    ):
        with pytest.raises(ValueError):
            verify_one(row, ref, {**oracle, **fields})
    with pytest.raises(ValueError):
        verify_one({**row, "passed": False}, ref, oracle)
    # A structurally valid but wrong checkpoint cannot give a positive verdict.
    owner = study.data.owners[4]
    study.prefixes[0, 1] = Prefix.capture(
        study.context(0, (study.data.owners[0],)), study.original[0]
    )
    assert not study.run(owner)[0]["passed"]


def test_signed_margin_and_scalar_bound():
    from erasemap.adam_margin import TARGET, margin, measure, optimal_ratio

    state = Adam.initial(17, 0)
    for rho in (0.0, nan, 0.0001):
        with pytest.raises(ValueError):
            measure(state, rho)
    p = optimal_ratio(TARGET)
    assert all(margin(p, TARGET, 0.0) > margin(other, TARGET, 0.0) for other in (p / 2, p * 2))
    oracle = json.loads(gzip.decompress(ORACLE.read_bytes()))["cases"][0]
    state = Adam(*(tuple(oracle[k]) for k in ("weights", "first", "second")), oracle["steps"])
    assert measure(state, 1e-5)["calibrated"] == 0
    tested = measure(state)
    assert tested["positive"] == tested["calibrated"] == 306
    assert tested["fixed"] <= tested["median"] <= tested["scalar_upper"] < 306
    assert measure(state, 0.1)["scalar_upper"] == 306
    partial = replace(state, second=(0.0, *state.second[1:]))
    assert measure(partial)["skipped"] == 1
