import io
import json
from itertools import product

import pytest

from erasemap.cli import main
from erasemap.overlay import Overlay, prefix_merge, resolve


def test_census_all_prefixes():
    # Every 3-item pair of ternary catalogues, every visible mixture, query sign, k and prefix.
    tables = list(product((-1, 0, 1), repeat=3))
    for a, b in product(tables, repeat=2):
        delta = Overlay.freeze([[x] for x in a], [[x] for x in b])
        for mix in set(product(*zip(a, b, strict=True))):
            reader = delta.bind([[v] for v in mix])
            for sign in (-1, 0, 1):
                actual = sorted((-sign * x, i) for i, x in enumerate(mix))
                expected = sorted((-sign * x, i) for i, x in enumerate(b))
                patches = [(-sign * x[0], i) for i, x in delta.patches]
                for k in range(1, 4):
                    bound = min(3, k + len(patches))
                    result, width = reader.query([sign], k)
                    assert result == expected[:k] and width <= bound
                    for length in range(bound + 1):
                        candidate = prefix_merge(actual[:length], patches, 3, k)
                        if candidate is not None or length == bound:
                            assert candidate == expected[:k]


def test_stopping_rule_can_require_every_extra_hit():
    p = [(99, 0), (100, 1)]
    hits = [(-9, 0), (-8, 1), (-7, 2), (-6, 3), (-5, 4)]
    assert prefix_merge(hits[:3], p, 5, 2) is None
    assert prefix_merge(hits[:4], p, 5, 2) == hits[2:4]
    assert prefix_merge(hits[:2], [(-11, 0), (-10, 1)], 5, 2) == [(-11, 0), (-10, 1)]


def test_current_drift_and_malformed_values():
    v = Overlay.freeze([[1], [2]], [[3], [2]])
    with pytest.raises(ValueError):
        v.bind([[1], [7]])
    with pytest.raises(ValueError):
        v.bind([[1], [2]]).query([True], 1)
    with pytest.raises(ValueError):
        prefix_merge([(3, 1), (3, 0)], [], 2, 1)
    with pytest.raises(ValueError):
        prefix_merge([(3, 1), (4, 1)], [], 2, 1)
    with pytest.raises(ValueError):
        resolve({})


def test_cli_including_endpoint_change_and_tie(monkeypatch, capsys):
    data = dict(
        old=[[6], [4], [3]],
        clean=[[1], [5], [3]],
        current=[[6], [5], [3]],
        queries=[[1], [-1], [0]],
        k=2,
    )
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(data)))
    assert main(["serve"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert [row["ids"] for row in result["results"]] == [[1, 2], [0, 2], [0, 1]]


def test_deleted_and_replaced_prefixes_exhaustively():
    for distances in product(range(2), repeat=4):
        order = sorted((d, i) for i, d in enumerate(distances))
        for modes in product(("keep", "drop", "update"), repeat=4):
            dropped = [i for i, m in enumerate(modes) if m == "drop"]
            patched = [(1 - distances[i], i) for i, m in enumerate(modes) if m == "update"]
            expected = sorted(patched + [(d, i) for d, i in order if modes[i] == "keep"])
            for k in range(1, len(expected) + 1):
                limit = min(4, k + len(dropped) + len(patched))
                for r in range(limit + 1):
                    found = prefix_merge(order[:r], patched, 4, k, deleted=dropped)
                    if found is not None or r == limit:
                        assert found == expected[:k]


def test_tombstones_fail_closed():
    for bad in [[True], [3], [1, 1], [-1], [0, 1], [2], None]:
        with pytest.raises(ValueError):
            prefix_merge([(1, 0)], [(1, 2)], 3, 2, deleted=bad)


def test_filter_restore_cli(monkeypatch, capsys):
    data = dict(n=4, k=2, prefix=[[1, 2], [3, 0]], patches=[], deleted=[2])
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(data)))
    assert main(["filter-restored"]) == 3
    assert json.loads(capsys.readouterr().out) == {"status": "NEED_MORE"}
    data["prefix"].append([4, 3])
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(data)))
    assert main(["filter-restored"]) == 0
    assert json.loads(capsys.readouterr().out) == {"status": "OK", "results": [[3, 0], [4, 3]]}
