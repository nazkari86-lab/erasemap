from itertools import product
from random import Random

import pytest

from erasemap import live_label_audit as api
from erasemap.live_external_audit import ModelTarget, StoreError
from erasemap.paired_probes import Paired, coverable, rank
from erasemap.step_witness import context_for
from experiments.run_paired import direct
from scripts.verify_consensus_tree import optimum


def test_extremal_tree():
    for n in range(1, 5):
        clean = [[0] * (3 * n)]
        test = Paired(clean, clean, 2, list(range(n)))
        for b in range(1, 3 * n + 1):
            rows = [[int(j // 3 == i) for j in range(n * 3)] for i in range(n)]
            hits = [test.worst_case(r, b)[0] == 0 for r in rows]
            assert sum(hits) == optimum(n, b) == coverable(n, b)
    for n, b in [(0, 1), (1, -1), (True, 2), (2, False)]:
        with pytest.raises(ValueError):
            coverable(n, b)


def test_query_traces():
    rng = Random(317)
    for n in [1, 3, 5, 11]:
        menu = [[rng.randrange(4) for _ in range(n * 3)] for _ in range(6)]
        order = list(range(n))
        rng.shuffle(order)
        tree = Paired(menu, menu, 4, order)
        for b in [1, 2, 4, 8, 16]:
            for row in [*menu[:2], [rng.randrange(4) for _ in range(3 * n)]]:
                possible, trials = tree.worst_case(row, b)
                assert trials == 1 + 3 * tree.run(row.__getitem__, b)["calls"]
                for i in range(6):
                    detected, count = direct(tree, row, i, b)
                    assert count == trials and detected == ((possible >> i) & 1 == 0)


def test_nonconstant_centers_and_stopping():
    # A locally nonconstant clean rule can be misclassified by voting.
    clean = [[0, 1, 1, 1, 0, 0, 0, 1, 0]]
    p = Paired(clean, clean, 2, [0, 1, 2])
    for i, y in product(range(9), range(2)):
        r = clean[0].copy()
        r[i] = y
        assert not p.run(r.__getitem__, 9)["detected"]
    assert p.run([1, 0].__getitem__, 9)["calls"] == 2
    assert p.run([0, 0, 0].__getitem__, 2)["calls"] == 2
    q = Paired(clean, clean, 2, [2, 1, 0])
    assert context_for(p, "a", "b", 8) != context_for(q, "a", "b", 8)
    assert len(rank(clean, clean * 3)) == 3
    for bad in ([0, 0, 2], [2, 3, 1], [0, 1], [-1, 0, 1]):
        with pytest.raises(ValueError):
            Paired(clean, clean, 2, bad)
    for b in [0, 17, 1.5, True]:
        with pytest.raises(ValueError):
            p.worst_case(clean[0], b)
        with pytest.raises(ValueError):
            p.run(lambda _: 1, b)
    with pytest.raises(ValueError):
        p.run(lambda _: True, 4)
    with pytest.raises(ValueError):
        p.route([])
    with pytest.raises(ValueError):
        p.guarantee(clean[0])


def test_live_bounds_include_changes_only_in_neighbours(monkeypatch):
    targets = {k: ModelTarget(k, "") for k in ("live", "restored")}
    args = dict(pairs="0\n1", depth="4", revision="test")

    def compare(mode):
        call_count = 0

        def service(url, key, token, d, **kwargs):
            nonlocal call_count
            xs = d["inputs"]
            ys = [int(x[0] >= 0.5) for x in xs]
            if url == "restored":
                call_count += 1
                if mode == "all":
                    ys = [1 - v for v in ys]
                if mode == "inside":
                    ys = [
                        1 - int(v) if 0.4375 < x[0] < 0.5 else v
                        for x, v in zip(xs, ys, strict=True)
                    ]
                if mode == "unstable" and call_count == 4:
                    ys[0] = 1 - ys[0]
                if mode == "changed" and call_count == 3:
                    url = "new"
            return dict(predictions=ys, model_version=url)

        monkeypatch.setattr(api, "_service_json", service)
        return api.compare_labels(targets, "restored", args, "test", neighbours=True)

    inside = compare("inside")
    assert inside["raw"] == inside["refined"] == 0 and inside["status"] == "DIFFERENT"
    assert inside["stability"]["lower"] == 2
    assert compare("all")["stability"]["lower"] == 4
    assert compare("none")["status"] == "NO_DIFFERENCE_OBSERVED"
    for case in ("unstable", "changed"):
        with pytest.raises(StoreError):
            compare(case)
