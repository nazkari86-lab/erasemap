import copy
import itertools
import json
import random

import pytest

from erasemap import live_label_audit
from erasemap.live_external_audit import ModelTarget
from erasemap.live_gap import compare_paths
from erasemap.live_stores import StoreError
from erasemap.rank_audit import rank
from erasemap.rank_replay import M_BANK, bank, compare, inspect_case, validate
from scripts.verify_gap_report import check, read
from scripts.verify_rank_oracle import rank as slow


def test_exact_upper_rank():
    rng = random.Random(721)
    for i in range(120):
        size = rng.choice([1, 3, 8, 19, 20])
        labels = rng.choice([2, 3, 10])
        width = rng.choice([1, 2, 4, 8])
        rows = [[rng.randrange(labels) for _ in range(width)] for _ in range(size + 1)]
        y = rows.pop()
        a = rank(rows, y, i % 2)
        assert (a.original, a.worst) == slow(rows, y, i % 2)
        assert a.original <= a.worst <= a.bound <= a.total
        assert a == rank(rows[::-1], y, i % 2)
        if a.replacement:
            j, z = a.replacement
            v = y.copy()
            v[j] = z
            assert rank(rows, v, 0).original == a.worst
    data = [[0, 0]] * 19
    assert rank(data, [1, 1], 1).unusual
    assert not rank(data, [1, 0], 1).unusual
    assert not rank([[0]] * 18, [1], 0).unusual
    assert rank([[0]] * 19, [0], 0).original == 20


def test_every_corrupted_candidate_has_superuniform_envelope():
    rng = random.Random(2459)
    for n in (20, 21, 40):
        pool = [[rng.randrange(4) for _ in range(6)] for _ in range(n)]
        alerts = 0
        for idx, y in enumerate(pool):
            rows = pool[:idx] + pool[idx + 1 :]
            clean = rank(rows, y, 0)
            alerts += int(clean.unusual)
            for j, z in itertools.product(range(6), range(4)):
                v = y.copy()
                v[j] = z
                assert rank(rows, v, 1).worst >= clean.original
        assert 20 * alerts <= n


def test_shape_and_scope():
    for g, y, b in [
        ([], [1], 0),
        ([[0]], [True], 0),
        ([[0]], [10], 1),
        ([[1, 2]], [1], 0),
        ([[0]], [1], True),
        ([[0]] * 256, [0], 0),
        ([[0] * 17], [1] * 17, 0),
    ]:
        with pytest.raises(ValueError):
            rank(g, y, b)
    for bad in [[], [[[0]] * 18], [[[0]] * 200, [[0]] * 56], [[[0]] * 19] * 3]:
        with pytest.raises(ValueError):
            compare(bad, [1], 0)
    rows = [[0, 0]] * 19
    assert compare([rows], [1, 1], 1)["status"] == "UNUSUAL"
    assert compare([rows, [[1, 1]] * 20], [1, 1], 1)["status"] == "INCONCLUSIVE"


def test_live_groups(monkeypatch):
    targets = {k: ModelTarget("http://127.0.0.1:8001/" + k, "secret") for k in ("live", "restored")}
    calls = []

    def service(url, h, key, body, **kwargs):
        calls.append(url)
        return dict(
            model_version=url.rsplit("/", 1)[1],
            predictions=[1 if url.endswith("live") else 0] * len(body["inputs"]),
        )

    monkeypatch.setattr(live_label_audit, "_service_json", service)
    g = "1,1\n" * 19
    params = dict(
        inputs="0\n1", scope="modes", errors="1", revision="rev", alternatives=g + "|\n" + g
    )
    for a in (g, "1,1\n" * 18 + "|" + g, g + "|" + g + "|" + g, "1,1\n" * 238 + "|" + g):
        with pytest.raises(StoreError):
            compare_paths(targets, "", dict(params, alternatives=a), "rev")
    assert not calls
    r = compare_paths(targets, "", params, "rev")
    assert r["status"] == "UNUSUAL" and len(calls) == 4 and "secret" not in json.dumps(r)
    assert len(r["calibration"][0]) == 19 and r["baseline"] == [1, 1]
    assert check(r) == "ARITHMETIC_ONLY UNUSUAL"
    for edit in (
        dict(calls=3),
        dict(tolerance=True),
        dict(observed=[1, 1]),
        dict(status="PROVED"),
        dict(ranks=[]),
        dict(extra=True),
        dict(calibration=[[[0, 0]] * 18]),
    ):
        with pytest.raises(ValueError):
            check(dict(r, **edit))


def test_replays_and_invalidation(tmp_path):
    f = dict(dataset="hand", context="4", example="4")
    r = inspect_case(f)
    assert read(json.dumps(r).encode()) == "MODES_REPLAY"
    assert [[a["worst"] for a in v["ranks"]] for v in r["trials"]] == [
        [20, 21],
        [1, 5],
        [1, 1],
        [1, 1],
    ]
    r["trials"][1]["status"] = "UNUSUAL"
    with pytest.raises(ValueError):
        check(r)
    assert inspect_case(dict(f, example="7"))["trials"][2]["status"] == "INCONCLUSIVE"
    for fields in (dict(f, example="0"), dict(f, dataset="other"), dict(f, context="49")):
        with pytest.raises(ValueError):
            inspect_case(fields)
    record = copy.deepcopy(bank(M_BANK, modes=True)["speech"][0])
    record["selected"]["agree"] = [0] * 8
    with pytest.raises(ValueError):
        validate(record, modes=True)
    with pytest.raises(ValueError):
        bank(M_BANK, modes=False)
