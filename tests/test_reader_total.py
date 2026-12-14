import json
from dataclasses import replace
from random import Random

import pytest

from erasemap.pair_data import public
from erasemap.proof_bundle import canonical_json
from erasemap.reader_ledger import Changed, Ledger, LedgerError, _decode
from erasemap.reader_packet import pin, read_packet, request
from erasemap.reader_pool import History, decide
from erasemap.reader_total import TOTAL, decide_total, encode_total, retained
from erasemap.total_span import pooled
from scripts.verify_total_span import exposed

BASE = dict(
    recipient="audit",
    dataset="mhealth",
    csv="",
    drop="1",
    lost="",
    blocked="",
    protect="1",
    cap="1",
)


def transfer(db, fields, prefix="total-"):
    p = db.handle(prefix + "prepare", fields)
    assert p["status"] == "READY" and "packet" not in p
    return db.handle(prefix + "issue", dict(fields, revision=p["revision"]))


def imported(item, recipient="audit"):
    return dict(
        dataset="mhealth", csv="", recipient=recipient, packet=item["packet"], digest=item["digest"]
    )


def test_non_nested_imports_are_not_a_union_release(tmp_path):
    db = Ledger(tmp_path / "a")
    for i in ("1", "2"):
        item = transfer(db, dict(BASE, drop=i, recipient="rec" + i))
        db.handle("import", imported(item))
    # a+b+c+... - a and a+b+c+... - b are not the total without both.
    # Neither individual is identifiable after adding the third aggregate here.
    fields = dict(BASE, drop="1,2,3")
    result = db.handle("total-prepare", fields)
    assert result["pooled"] == []
    assert result["status"] == "READY"
    assert db.handle("prepare", fields)["status"] != "DIFFERENCE"
    transfer(db, fields)
    assert db.handle("total-prepare", BASE)["status"] == "REINSTATE"


def test_mixed_history_and_incompatibility(tmp_path):
    db = Ledger(tmp_path / "db")
    old = transfer(db, BASE, "")
    nextq = dict(BASE, drop="1,2,3")
    assert db.handle("prepare", nextq)["status"] == "PROTECTED"
    assert db.handle("total-prepare", nextq)["history"]["exposed"] == [6]
    assert db.handle("total-prepare", dict(BASE, drop="1,2"))["status"] == "DIFFERENCE"
    new = transfer(db, nextq)
    assert new["history"]["total_groups"] == 1
    assert new["history"]["exposed"] == [6]
    assert transfer(Ledger(db.path), nextq)["duplicate"]
    assert db.handle("prepare", BASE)["status"] == "REINSTATE"
    assert db.handle("import", imported(new))["duplicate"]
    assert db.handle("import", imported(old))["duplicate"]
    with pytest.raises(Changed):
        db.handle("import", dict(imported(new), dataset="har"))
    other = Ledger(tmp_path / "b")
    other.handle("import", imported(new))
    result = other.handle("import", imported(old))
    assert result["history"] == new["history"]


def test_zero_cap_has_no_individual_payload(tmp_path):
    db = Ledger(tmp_path / "a")
    args = dict(BASE, cap="0", lost="1,2,3,4,5,6,7,8")
    assert db.handle("prepare", args)["status"] == "LIMIT"
    p = db.handle("total-prepare", args)
    assert p["status"] == "READY" and p["plan"]["read"] == 0
    fields = dict(args, revision=p["revision"])
    with pytest.raises(Changed):
        db.handle("issue", fields)
    with pytest.raises(Changed):
        db.handle("total-issue", dict(fields, drop="2"))
    new = transfer(db, args)
    packet = json.loads(new["packet"])
    assert packet["schema"] == TOTAL
    assert set(packet) == {
        "schema",
        "cap",
        "protect",
        "blocked",
        "drop",
        "ids",
        "total",
        "dimensions",
        "classes",
    }
    recv = read_packet(new["packet"].encode(), new["digest"])
    assert recv["mode"] == "total" and not recv["plan"]["exposed"]
    assert recv["state"] == retained(public("mhealth"), (0,)).digest
    assert db.handle("prepare", BASE)["status"] == "LIMIT"
    assert db.handle("total-prepare", dict(args, blocked="3"))["status"] == "UNAVAILABLE"
    assert db.handle("total-prepare", dict(BASE, drop="1,3"))["status"] == "DIFFERENCE"
    assert transfer(db, dict(BASE, drop="1,2,3"))["history"]["total_groups"] == 2


def test_bad_totals_rejected():
    data = public("emg")
    q = request(data, (0,), (), (), True, 0)
    b = encode_total(q, retained(data, q.drop))
    obj = json.loads(b)
    for change in (
        dict(counts=[]),
        dict(ids=[1] * 8),
        dict(drop=[1, 1]),
        dict(drop=[]),
        dict(protect=0),
        dict(cap=-1),
        dict(total=3),
        dict(blocked=[0]),
        dict(schema="other"),
        dict(total=obj["total"][:-4]),
        dict(dimensions=False),
    ):
        raw = canonical_json(dict(obj, **change))
        with pytest.raises(ValueError):
            read_packet(raw, pin(raw))
    for value in (None, [], {"totals": [[0, 1]]}, {"totals": "bad"}):
        s = json.dumps(value)
        with pytest.raises(LedgerError):
            _decode(s, pin(s.encode()))


def test_projection_matches_independent_row_space():
    rng = Random(15039)
    for _ in range(500):

        def group(k):
            return tuple(sorted(rng.sample(range(8), k)))

        order = tuple(rng.sample(range(8), 8))
        files = group(rng.randrange(9))
        raw = group(rng.randrange(4))
        totals = tuple(group(rng.randrange(5, 8)) for _ in range(rng.randrange(1, 7)))
        assert pooled(order, files, raw, totals) == exposed(order, files, raw, totals)


def test_combination_of_totals_and_pairs():
    first = request(public("emg"), (0,), (), (), True, 5)
    hist = History().add_total(first)
    q = replace(first, drop=(0, 2, 3))
    h = hist.add_total(q)
    assert not h.seen(q.order)
    assert decide_total(q, h).status == "READY"
    for i in range(8):
        r = replace(q, lost=(i,))
        d = decide(r, h)
        if d.choice:
            after = h.add(r, d.choice)
            assert d.after == exposed(r.order, after.files, after.raw, after.totals)
            assert not set(d.after).intersection(q.drop)
