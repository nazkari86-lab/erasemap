import json
from dataclasses import replace
from fractions import Fraction as F

import pytest

from erasemap.fork_audit import DESIGNS, _inverse, design, replies, rounded, score, states
from erasemap.fork_panel import inspect_case
from erasemap.pair_data import custom, public
from erasemap.reader_packet import pin, request
from erasemap.reader_total import encode_total
from scripts.verify_fork_inverse import recover
from scripts.verify_fork_report import check

CSV = "owner,class,x1,x2\n" + "".join(
    f"{i},{j % 2 + 1},{80 * i + j},{60 * j - i}\n" for i in range(1, 11) for j in range(6)
)
BASE = dict(dataset="chest", excluded="1", csv="", packet="", digest="", places="8", fault="old")


def test_chest_hidden_state_and_control():
    r = inspect_case(BASE)
    assert r["exact"] == "DIFFERENT" and r["visible"] == "DIFFERENT"
    assert r["before"]["changed"] == 0 and r["after"]["changed"] == 166
    assert (r["repaired"]["changed"], r["test"], r["retained"]) == (0, 1680, 1680)
    assert r["after"]["correct"] == 656
    assert check(json.dumps(r)) == "DIFFERENT"
    r["after"]["changed"] = 0
    with pytest.raises(ValueError):
        check(json.dumps(r))
    clean = inspect_case(dict(BASE, fault="clean"))
    assert clean["visible"] == "INCONCLUSIVE" and clean["exact"] == "MATCH"
    assert not any(clean["observed"].values())


def test_pinned_aggregate_against_own_table():
    data = custom(CSV)
    good, _, bad = states(data, (0,))
    req = request(data, (0,), (), (), True, 1)
    for sample, status in [(good, "MATCH"), (bad, "DIFFERENT")]:
        raw = encode_total(req, sample)
        params = dict(
            BASE, dataset="csv", csv=CSV, packet=raw.decode(), digest=pin(raw), fault="packet"
        )
        answer = inspect_case(params)
        assert (
            answer["exact"] == status
            and check(json.dumps(answer), CSV, raw.decode(), pin(raw)) == status
        )
        assert not {"csv", "packet", "digest"} & answer["fields"].keys()
        assert "weights" not in json.dumps(answer)
        for edit in [dict(excluded="2"), dict(digest="0" * 64), dict(fault="old"), dict(csv="")]:
            with pytest.raises(ValueError):
                inspect_case(dict(params, **edit))
    tiny = inspect_case(dict(BASE, dataset="csv", csv=CSV, places="4", fault="quantum"))
    assert tiny["exact"] == "DIFFERENT"


def test_inconclusive_at_four_places():
    data = public("chest")
    clean, _, tiny = states(data, (0,))
    p = design(18, 7, "D")
    assert clean != tiny
    assert rounded(replies(clean, p), "4") == rounded(replies(tiny, p), "4")
    assert rounded(replies(clean, p), "6") != rounded(replies(tiny, p), "6")
    result = inspect_case(dict(BASE, fault="quantum", places="4"))
    assert (result["visible"], result["exact"]) == ("INCONCLUSIVE", "DIFFERENT")


def test_all_designs_equal_fit_and_singular_input():
    data = custom(CSV)
    clean, *_ = states(data, (0, 2, 4))
    for key in DESIGNS:
        p = design(2, 2, key)
        t = replies(clean, p)
        assert score(clean, t, p).passed and len(t) == 4
        flat = (t[0],) * len(t)
        assert score(clean, flat, p).error is None
        damaged = tuple(replace(h, weights=(h.weights[0], *t[0].weights[1:])) for h in t)
        assert score(clean, damaged, p).error is None
    with pytest.raises(ArithmeticError):
        _inverse(((1.0, 2.0), (2.0, 4.0)))
    with pytest.raises(ValueError):
        design(0, 2, "E")
    with pytest.raises(ValueError):
        rounded((), "3")


def test_exact_identity_from_swapping_labels():
    # Each design yields a full rank probe basis. Check the inverse identity
    # against class swaps on a small raw, balanced feature table.
    d = 3
    for key in ("C", "D", "E"):
        p = design(d, 2, key)
        points = [tuple(F(x, 10000) for x in r[1:]) for r in p.rows]
        table = points + [(-x, -y, -z) for x, y, z in points]
        n = len(table)
        xx = [[sum(v[i] * v[j] for v in table) for j in range(d)] for i in range(d)]
        var = [xx[i][i] / n + F(1, 100000) for i in range(d)]
        system = [
            [v + (var[i] if i == j else 0) for j, v in enumerate(r)] for i, r in enumerate(xx)
        ]
        probes = [[v[j] - points[0][j] for j in range(d)] for v in points[1:]]

        # Cramer's rule independently computes the raw responses to class swaps.
        def det(a):
            if len(a) == 1:
                return a[0][0]
            return sum(
                (-1) ** j * x * det([r[:j] + r[j + 1 :] for r in a[1:]]) for j, x in enumerate(a[0])
            )

        contrasts = [
            [
                det([v if j == i else r for j, r in enumerate(system)]) / det(system)
                for i in range(d)
            ]
            for v in probes
        ]
        result = recover([0] * d, var, [(0, 0)] * d, [F(2, n), F(n - 2, n)], n, probes, contrasts)
        assert result[0] == (n, 0, 0, 0, 2, n - 2)
        assert [list(row[1:4]) for row in result[1:]] == xx
        assert all(row[-2:] == (0, 0) for row in result[1:])


def test_validation_and_report():
    for edit in [
        dict(excluded=""),
        dict(fault="oops"),
        dict(excluded="8,1"),
        dict(dataset="har", excluded="2"),
        dict(csv=CSV),
        dict(places="0"),
        dict(digest="a"),
        dict(packet="!" * 40001),
        dict(dataset="other"),
    ]:
        with pytest.raises(ValueError):
            inspect_case(dict(BASE, **edit))
    for invalid in ("", "[]", '{"fields":{},"fields":{}}', '{"fields":{}}'):
        with pytest.raises(ValueError):
            check(invalid)


def test_browser_numeric_serialization_and_boolean_rejection():
    report = inspect_case(dict(BASE, dataset="csv", csv=CSV, fault="clean"))
    report["methods"]["C"]["energy"] = 2
    assert check(json.dumps(report), CSV) == "MATCH"
    report["methods"]["C"]["error"] = False
    with pytest.raises(ValueError):
        check(json.dumps(report), CSV)
    report["methods"]["C"]["energy"] = True
    with pytest.raises(ValueError):
        check(json.dumps(report), CSV)
