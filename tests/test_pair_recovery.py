import json
from dataclasses import replace
from itertools import product

import pytest

from erasemap.cohort_head import fit
from erasemap.pair_archive import DELETIONS, edges, plan, restore
from erasemap.pair_data import custom, public
from erasemap.pair_replay import DUPLICATES, inspect_case, pack, recover
from erasemap.ridge_state import Statistics
from experiments.pair_minimax import signature
from scripts.verify_normalized_head import reference
from scripts.verify_pair_rank import count, isolated, minimum
from scripts.verify_pair_report import check

ORDER = tuple(range(8))
COLUMNS = "owner,class,x1,x2\n"
CSV = COLUMNS + "".join(f"{i},{1 + i % 2},{100 * i},50\n" for i in range(1, 11))
FIELDS = dict(dataset="csv", excluded="1", fault="hidden", policy="cycle", loss="0", csv=CSV)


def test_model_controls():
    demo = inspect_case(dict(FIELDS, dataset="mhealth", csv=""))
    assert [demo[k]["changed"] for k in ("before", "continued", "repaired")] == [0, 3, 0]
    assert demo["receipt"]["read"] == 315
    exported = json.dumps(demo).replace('"max_gap": 0.0', '"max_gap": 0')
    assert check(exported) == "MATCH_WITH_DIRECT_REFIT"
    with pytest.raises(ValueError):
        check(exported.replace('"max_gap": 0,', '"max_gap": false,', 1))
    control = inspect_case(
        dict(FIELDS, dataset="har", fault="normalizer", csv="", policy="duplicate")
    )
    assert control["head_equal"] and not control["normalized"]
    assert control["before"]["changed"] == 32
    assert public("mhealth").counts[0] == 343
    r = inspect_case(FIELDS)
    assert "csv" not in r["fields"] and "x1" not in str(r)
    assert check(json.dumps(r), CSV) == "MATCH_WITH_DIRECT_REFIT"
    with pytest.raises(ValueError):
        check(json.dumps(r))
    r["receipt"]["read"] += 1
    with pytest.raises(ValueError):
        check(json.dumps(r), CSV)
    assert inspect_case(dict(FIELDS, policy="balanced", fault="head", loss="5"))["equal"]
    for invalid in (
        dict(dataset="bad"),
        dict(loss="-1"),
        dict(excluded="2,2"),
        dict(csv=""),
        dict(fault="wrong"),
        dict(dataset="har"),
    ):
        with pytest.raises(ValueError):
            inspect_case(dict(FIELDS, **invalid))


def test_bad_upload():
    for s in (
        "",
        CSV + "\n",
        CSV.replace("owner", "name"),
        CSV.replace("2,1,200", "9,1,200"),
        CSV.replace(",50", ",1.4"),
        CSV.replace(",50", ",10001"),
        CSV.replace("9,2", "9,4"),
        CSV.replace("10,1", "10,0"),
        CSV + "1,2,3,4,5\n",
        CSV + "\x00",
    ):
        with pytest.raises(ValueError):
            custom(s)


def test_pair_deletions_and_corruption():
    data = custom(CSV)
    for layout in (edges(ORDER), DUPLICATES):
        for drop in DELETIONS:
            keep = {i: r for i, r in enumerate(data.train) if i not in drop}
            correct = data.block(tuple(x for r in keep.values() for x in r))
            inv, blobs = pack(data, layout, correct.digest)
            for lost in range(-1, 8):
                allowed = {
                    i: b
                    for i, b in enumerate(blobs)
                    if i != lost and set(layout[i]).isdisjoint(drop)
                }
                value, ticket = recover(inv, allowed, keep, ORDER, drop, lost)
                assert value == correct and ticket.read == len(ticket.raw)
                assert all(i in allowed for i, _ in ticket.files)
        drop = (1,)
        keep = {i: r for i, r in enumerate(data.train) if i not in drop}
        target = data.block(tuple(x for r in keep.values() for x in r))
        inv, blobs = pack(data, layout, target.digest)
        slots = dict(enumerate(blobs))
        value, bill = recover(inv, slots, keep, ORDER, drop, -1)
        assert value == target
        with pytest.raises(ValueError):
            recover(replace(inv, expected="0" * 64), slots, keep, ORDER, drop, -1)
        with pytest.raises(ValueError):
            recover(inv, slots, {}, ORDER, drop, -1)
        i = bill.files[0][0]
        slots[i] = bytes(len(slots[i]))
        with pytest.raises(ValueError):
            recover(inv, slots, keep, ORDER, drop, -1)


def test_rational_bounds_and_signed_optimum():
    cost = (2, 10, 1, 9, 3, 7, 4, 7)
    p = plan(ORDER, (0, 4, 6), -1, cost)
    assert p.cost < plan(ORDER, (0, 4, 6), -1, cost, positive=True).cost
    assert (2, -1) in p.raw

    def forbidden(_):
        raise AssertionError("Unexpected read")

    for invalid in (
        replace(p, raw=((0, 1),)),
        replace(p, files=((0, 1),)),
        replace(p, cost=99),
        replace(p, files=p.files * 2),
        replace(p, files=()),
        replace(p, lost=p.files[0][0]),
    ):
        with pytest.raises(ValueError):
            restore(invalid, cost, forbidden, forbidden)
    assert isolated(edges(ORDER)) == []
    assert isolated(((0, 1), (1, 2), (2, 0))) == [0, 1, 2]
    assert count(8, 8) == 12973576 and signature(DUPLICATES)[1] == 384
    for drop, loss in product(((3, 6), (0, 2, 4)), range(-1, 8)):
        graph = tuple(
            e for i, e in enumerate(edges(ORDER)) if i != loss and set(e).isdisjoint(drop)
        )
        assert (
            minimum(tuple(i for i in ORDER if i not in drop), graph, cost)
            == plan(ORDER, drop, loss, cost).cost
        )


def test_constant_column():
    rows = ((1, 10, 500), (2, 10, 0), (2, 10, -1000))
    obj = fit(Statistics.from_rows(rows, 2, 2))
    mean, sd, weights = reference(rows, 2)
    assert mean == obj.center and sd == obj.scale
    for a, b in zip(weights, obj.weights, strict=True):
        assert a == pytest.approx(b, abs=1e-10)
