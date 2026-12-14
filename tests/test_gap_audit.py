"""Scope, evidence minimality and read-only service checks."""

import random

import pytest

from erasemap import gap_replay, live_label_audit
from erasemap.gap_audit import assess, design
from erasemap.live_external_audit import ModelTarget
from erasemap.live_gap import compare_paths
from erasemap.live_stores import StoreError
from scripts.verify_gap_witness import minimum


def test_minimum_random_and_structured():
    rng = random.Random(20261215)
    for width in range(1, 12):
        for t in (0, 1):
            for _ in range(60):
                rows = [
                    [rng.randrange(3) for _ in range(width)] for _ in range(rng.randrange(1, 9))
                ]
                labels = [rng.randrange(3) for _ in range(width)]
                decision = assess(labels, rows, t, complete=True)
                assert decision.witness == minimum(labels, rows, t)
                assert bool(decision.possible) == (decision.witness is None)
    paths = [[int(i == j) for i in range(16)] for j in range(16)]
    assert assess([0] * 16, paths, 0, complete=True).witness == list(range(16))
    assert assess([0] * 16, paths, 1, complete=True).witness is None
    x = assess([0, 0, 0, 0], [[1, 1, 0, 0], [0, 0, 1, 1]], 1, complete=False)
    assert not x.possible and x.status == "UNVERIFIED" and x.witness is None
    with pytest.raises(ValueError):
        assess([False], [[0]], 0, complete=True)
    with pytest.raises(ValueError):
        design([], [])


def test_replay_scope_and_seed(monkeypatch, tmp_path):
    args = dict(
        seed="1877",
        speaker="4",
        first="6",
        second="5",
        budget="8",
        source="stale",
        scope="gap",
        change="0",
    )
    trial = gap_replay.inspect_case(args)
    passive, coast, ordinary, joint = trial["arms"]
    assert joint["before_width"] >= 16
    assert passive["possible"] == [1, 4, 5]
    assert coast["witness"] == [0, 1, 5, 6]
    assert ordinary["witness"] == [2, 3]
    for scope in ("gap", "known", "incomplete"):
        for b in ("4", "8", "16"):
            params = dict(args, scope=scope, change="1", budget=b, source="clean")
            for a in gap_replay.inspect_case(params)["arms"]:
                assert a["status"] == ("UNVERIFIED" if scope == "incomplete" else "INCONCLUSIVE")
                assert 5 in [a["paths"][j] for j in a["possible"]]
                assert a["witness"] is None
    with pytest.raises(ValueError):
        gap_replay.inspect_case(dict(args, seed="42"))
    gap_replay.dataset.cache_clear()
    changed = tmp_path / "changed.gz"
    changed.write_bytes(gap_replay.gzip.compress(b"{}"))
    monkeypatch.setattr(gap_replay, "BANK", changed)
    with pytest.raises(ValueError, match="changed"):
        gap_replay.dataset()


def test_connected_gap(monkeypatch):
    called = []
    targets = {k: ModelTarget("http://127.0.0.1:8001/" + k, "secret") for k in ("live", "restored")}
    fields = dict(
        inputs="0\n1\n2\n3", alternatives="1,1,0,0", scope="complete", errors="1", revision="v1"
    )
    mode = "ok"

    def post(url, header, key, body, **kwargs):
        called.append(url)
        xs = [int(x[0]) for x in body["inputs"]]
        live = url.endswith("live")
        classes = [int(i >= 2) if live else 0 for i in xs]
        if mode == "drift" and xs[0] == 3:
            classes[0] = 9
        if mode == "digits" or (mode == "mixed" and live) or (mode == "flip" and xs[0] == 3):
            classes = list(map(str, classes))
        if mode == "string":
            classes = ["x"] * len(xs)
        name = "working" if live or mode == "same" else "old"
        return dict(model_version=name, predictions=classes)

    def check(pin="old", **extra):
        return compare_paths(targets, pin, dict(fields, **extra), "v1")

    monkeypatch.setattr(live_label_audit, "_service_json", post)
    for bad in (
        dict(revision="expired"),
        dict(errors="2"),
        dict(scope="unknown"),
        dict(inputs="0\n0"),
        dict(alternatives="1"),
        dict(alternatives="0,1,2,10"),
        dict(alternatives="0,0,0,0\n" * 256),
    ):
        with pytest.raises(StoreError):
            check(**bad)
    assert not called
    a = check()
    assert a["calls"] == len(called) == 4 and "secret" not in str(a)
    assert a["witness"] == [0, 1, 2, 3]
    assert a["status"] == "INCONSISTENT" and "inputs" not in a
    assert check(alternatives="0,0,0,0")["status"] == "INCONCLUSIVE"
    assert check(scope="open")["status"] == "UNVERIFIED"
    assert check(inputs="0", alternatives="1", errors="0")["possible"] == [0]
    with pytest.raises(StoreError):
        check(pin="wrong")
    mode = "digits"
    assert check() == a
    for case in ("same", "string", "drift", "mixed", "flip"):
        mode = case
        with pytest.raises(StoreError):
            check(pin="")


def test_exported_answer_recheck(monkeypatch):
    import json

    from scripts.verify_gap_report import check, read

    args = dict(
        seed="1877",
        speaker="4",
        first="6",
        second="5",
        budget="8",
        source="stale",
        scope="gap",
        change="0",
    )
    trial = gap_replay.inspect_case(args)
    assert read(json.dumps(trial).encode()) == "FSDD_REPLAY"
    trial["arms"][0]["possible"] = []
    with pytest.raises(ValueError):
        check(trial)
    with pytest.raises(ValueError):
        read(b'{"schema":1,"schema":2}')
    seen = []

    def service(url, header, key, body, **kwargs):
        seen.append(url)
        return dict(
            model_version=url, predictions=[int(url.endswith("live"))] * len(body["inputs"])
        )

    monkeypatch.setattr(live_label_audit, "_service_json", service)
    targets = {k: ModelTarget("http://127.0.0.1/" + k, "") for k in ("live", "restored")}
    fields = dict(revision="1", inputs="0\n1\n2", errors="1", scope="complete", alternatives="")
    data = compare_paths(targets, "", fields, "1")
    assert check(data) == "ARITHMETIC_ONLY INCONSISTENT"
    for edit in (
        dict(calls=3),
        dict(witness=[0, 2]),
        dict(tolerance=True),
        dict(complete=False),
        dict(status="PROVED"),
        dict(distances=[1]),
        dict(possible=[0]),
    ):
        with pytest.raises(ValueError):
            check(dict(data, **edit))
    assert len(seen) == 4


def test_two_states_one_hidden_batch():
    from scripts.verify_gap_report import check

    # Each half admits a different trajectory but they cannot be combined.
    clean = [[1, 1, 0, 0], [0, 0, 1, 1]]
    observed = [0, 0, 0, 0]
    assert all(
        assess([0, 0], [r[j : j + 2] for r in clean], 1, complete=True).possible for j in (0, 2)
    )
    assert assess(observed, clean, 1, complete=True).witness == [0, 1, 2, 3]
    params = dict(
        seed="2083",
        speaker="4",
        first="6",
        second="5",
        source="stale",
        scope="gap",
        budget="8",
        change="0",
    )
    report = gap_replay.inspect_case(params)
    assert check(report) == "OPTDIGITS_REPLAY"
    linked = report["arms"][3]
    assert linked["arm"] == "joint" and len(linked["points"]) <= 8
    assert min(linked["points"]) < linked["before_width"] <= max(linked["points"])
    report["arms"][3]["points"].reverse()
    with pytest.raises(ValueError):
        check(report)
