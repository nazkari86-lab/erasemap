from itertools import product
from random import Random

import pytest

from erasemap.adaptive_labels import Router
from erasemap.label_routes import replay
from erasemap.label_shadow import shadow_plan
from experiments.run_adaptive_labels import NEW, evaluate
from experiments.run_labels import read_gzip
from experiments.verify_label_routes import verify


def test_arbitrary_paths_and_early_stopping():
    rng = Random(9817)
    for _ in range(120):
        classes = rng.randint(2, 5)
        width = rng.randint(1, 11)
        rows = [[rng.randrange(classes) for _ in range(width)] for _ in range(10)]
        prefix = rng.sample(range(width), rng.randint(0, min(width, 3)))
        for t in (0, 1):
            plan = Router(rows[:3], rows[3:9], classes, prefix, t)
            row = rows[-1]
            for budget in sorted({1, 2, 4, 8, 16}):
                verify(plan, row, budget)
            for r in rows[:3]:
                x = r.copy()
                if t:
                    i = rng.randrange(width)
                    x[i] = (x[i] + 1) % classes
                assert not plan.run(x.__getitem__, 16)["detected"]
                assert plan.guarantee(x) == 0


def test_local_short_bank_and_unlisted_labels():
    clean = [[0] * 5]
    stale = [[1, 1, 1, 0, 0]]
    proxy = stale * 3
    orders = shadow_plan(clean, proxy)
    d = replay(clean, proxy, orders, stale, clean, 3)
    assert d["modes"]["robust"]["minimum"] == {"stale": [3], "two": [0]}
    assert "2,1" in d["modes"]["robust"]["plans"]
    p = Router(clean, proxy, 3, [0, 1], 1)
    assert p.run(stale[0].__getitem__, 16)["calls"] == 2
    for pair in product(range(3), repeat=2):
        assert sorted(p.route(pair)) == list(range(5))
    for invalid in ([], [1], [True] * 5, [-1] * 5, [3] * 5):
        with pytest.raises(ValueError):
            p.guarantee(invalid)
    for prefix in ([0, 1, 2, 3], [0, 0], [True], [-1]):
        with pytest.raises(ValueError):
            Router(clean, proxy, 3, prefix, 0)
    for c, t in ((1, 0), (11, 1), (3, True), (3, 2)):
        with pytest.raises(ValueError):
            Router(clean, proxy, c, [0], t)
    for b in (0, True, 17):
        with pytest.raises(ValueError):
            p.run(clean[0].__getitem__, b)
    with pytest.raises(ValueError):
        p.run(lambda _: 9, 1)


def test_generated_inputs_and_order_integrity():
    rows = read_gzip(NEW)["cases"]
    for r in (rows[0], rows[-1]):
        result = evaluate(r)
        assert len(result["one"]["both"]["route"]) == 16
        r["orders"]["shadow3"].reverse()
        with pytest.raises(ValueError):
            evaluate(r)


def test_exponential_selector_family():
    # Three independent copies of each address bit and each private probe.
    # A robust fixed schedule must hit all 12 private probes for four groups.
    for t in (0, 1):
        copies = 2 * t + 1
        clean = []
        stale = []
        for i in range(4):
            address = [i >> j & 1 for j in range(2) for _ in range(copies)]
            clean.append(address + [0] * (4 * copies))
            stale.append(address + [int(i == j) for j in range(4) for _ in range(copies)])
        from scripts.verify_adaptive_paths import check

        def select(history, copies=copies):
            if len(history) < 2 * copies:
                return len(history)
            i = sum(
                (sum(y for _, y in history[j * copies : (j + 1) * copies]) > copies // 2) << j
                for j in range(2)
            )
            return i * copies + len(history)

        for row in stale:
            assert check(clean, row, 2, 3 * copies, select, t)["guaranteed"]
