import io
import json
import sqlite3
from itertools import product

import pytest

from erasemap.bounded import Manifest, rank
from erasemap.cli import main
from erasemap.target_store import TargetStore


def test_arbitrary_mixtures():
    vectors = list(product((-1, 0, 2), repeat=2))
    for u, v in product(vectors, repeat=2):
        old = [u, v, [0, 0]]
        clean = [v, u, [0, 0]]
        manifest = Manifest.freeze(old, clean)
        for state in product(*zip(old, clean, strict=True)):
            snap = manifest.bind(state)
            for q in vectors:
                by_score = sorted((-(x * q[0] + y * q[1]), j) for j, (x, y) in enumerate(clean))
                for k in (1, 2, 3):
                    exact, reads = snap.query(q, clean.__getitem__, k)
                    base, other = snap.query(q, clean.__getitem__, k, project=False)
                    assert exact == base == by_score[:k]
                    assert set(reads) <= set(other)
                    assert all(state[j] != clean[j] for j in reads)


def test_fail_closed():
    view = Manifest.freeze([[1, 0], [1, 1]], [[0, 2], [1, 1]])
    for invalid in [[[1, 0], [0, 1]], [[1, 2], [1, 1]]]:
        with pytest.raises(ValueError):
            view.bind(invalid)
    snap = view.bind([[1, 0], [1, 1]])
    with pytest.raises(ValueError, match="published"):
        snap.query([0, 1], lambda j: [0, -2], 1)
    for q in ([True, 2], [1.0, 2], [1]):
        with pytest.raises(ValueError):
            snap.query(q, None, 1)
    for bounds in [[1, -1], [1, False], [1]]:
        with pytest.raises(ValueError):
            rank([0, 1], bounds, lambda j: 0, 1)


def test_server_and_disk(tmp_path, monkeypatch, capsys):
    old = [[11, 0], [0, 2], [1, 0]]
    clean = [[8, 1], [0, 3], [0, 1]]
    q = [1, 1]
    payload = dict(old=old, current=old, clean=clean, k=1, queries=[q])
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    assert main(["serve", "--bounded"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["results"] == [{"ids": [0], "scores": [9], "fetched": [0]}]
    db = TargetStore.create(tmp_path / "tested ?x#.sqlite", old, clean)
    with pytest.raises(FileExistsError):
        TargetStore.create(db.path, old, clean)
    with db.open_snapshot(old) as search:
        assert search(q, 1) == ([(-9, 0)], [0])
    with db.open_snapshot(clean) as search:
        assert search(q, 1) == ([(-9, 0)], [])
    for update, why in [
        ("UPDATE vectors SET coords='[8,-1]' WHERE id=0", "published"),
        ("DELETE FROM vectors WHERE id=0", "Missing"),
    ]:
        con = sqlite3.connect(db.path)
        con.execute(update)
        con.commit()
        con.close()
        with db.open_snapshot(old) as search, pytest.raises(ValueError, match=why):
            search(q, 1)


def test_snapshot_cache_is_local_and_bounded(tmp_path):
    old = [[0, 0], [0, 0], [0, 0]]
    clean = [[5, 0], [0, 4], [-3, 0]]
    store = TargetStore.create(tmp_path / "test.sqlite", old, clean)
    sql = []
    with store.open_snapshot(old, cache_size=1, trace=sql.append) as search:
        first = search([1, 0], 1)
        assert search([2, 0], 1) == ([(-10, 0)], [])
        assert search([0, 1], 1) == ([(-4, 1)], [1])
        assert search([1, 0], 1) == first == ([(-5, 0)], [0])
        assert [s.split("=")[-1] for s in sql if s.startswith("SELECT")] == ["0", "1", "0"]
    with pytest.raises(RuntimeError, match="Closed"):
        search([1, 0], 1)
    with store.open_snapshot(old) as search:
        assert search([1, 0], 1) == search([1, 0], 1) == first
    con = sqlite3.connect(store.path)
    try:
        con.execute("UPDATE vectors SET coords='[4,0]' WHERE id=0")
        con.commit()
    finally:
        con.close()
    with (
        store.open_snapshot(old, cache_size=1) as search,
        pytest.raises(ValueError, match="published"),
    ):
        search([1, 0], 1)


@pytest.mark.parametrize("size", [True, -1, 1.5, None])
def test_invalid_capacity(tmp_path, size):
    store = TargetStore.create(tmp_path / "test.sqlite", [[0]], [[1]])
    with pytest.raises(ValueError, match="cache size"), store.open_snapshot([[0]], cache_size=size):
        pass


def test_query_reference_changes_winner_and_checks_order(monkeypatch, capsys):
    # Repeated IDs must be refreshed consistently, even when the catalogue is final.
    rows = [[3, 0], [0, 2], [0, 2]]
    data = dict(
        old=rows,
        current=rows,
        clean=rows,
        queries=[[1, 0], [1, 0], [1, 0]],
        query_ids=["b", "a", "b"],
        clean_queries={"a": [1, 0], "b": [0, 1]},
        k=1,
    )
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(data)))
    assert main(["serve", "--bounded", "--require-reference"]) == 0
    reply = json.loads(capsys.readouterr().out)
    assert reply["query_scope"] == "TARGET_TABLE"
    assert reply["replaced_query_indices"] == [0, 2]
    assert [r["ids"] for r in reply["results"]] == [[1], [0], [1]]
    assert [r["scores"] for r in reply["results"]] == [[2], [3], [2]]
    assert not any(r["fetched"] for r in reply["results"])


def test_query_refresh_recomputes_bounds_and_scores():
    from erasemap.bounded import resolve

    data = dict(old=[[1, 0], [0, 1]], current=[[1, 0], [0, 1]], clean=[[2, 0], [0, 3]], k=1)
    raw = resolve(dict(data, queries=[[1, 0]]))
    assert raw["query_scope"] == "AS_SUPPLIED"
    assert raw["results"][0]["ids"] == [0]
    for vector in [[0, 1], [3, 0], [0, 0]]:
        result = resolve(dict(data, queries=[[1, 0]], query_ids=["x"], clean_queries={"x": vector}))
        assert result["results"] == resolve(dict(data, queries=[vector]))["results"]


@pytest.mark.parametrize(
    "fields",
    [
        {},
        {"query_ids": ["x"]},
        {"clean_queries": {"x": [1]}},
        {"query_ids": ["x"], "clean_queries": {"y": [1]}},
        {"query_ids": ["x", "y"], "clean_queries": {"x": [1]}},
        {"query_ids": ["x"], "clean_queries": {"x": [True]}},
        {"query_ids": ["x"], "clean_queries": {"x": [1, 2]}},
        {"query_ids": [""], "clean_queries": {"": [1]}},
    ],
)
def test_missing_or_malformed_reference_stops_before_output(fields, monkeypatch, capsys):
    data = dict(old=[[1]], current=[[1]], clean=[[1]], k=1, queries=[[1]], **fields)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(data)))
    assert main(["serve", "--bounded", "--require-reference"]) == 2
    assert capsys.readouterr().out == ""
