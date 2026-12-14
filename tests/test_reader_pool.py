import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from random import Random

import pytest

from erasemap.pair_data import public
from erasemap.proof_bundle import canonical_json
from erasemap.reader_ledger import Changed, Ledger, LedgerError, demonstration, recipient_key
from erasemap.reader_packet import EXPLICIT, parse, pin, publish, read_packet, request
from erasemap.reader_panel import prepare
from erasemap.reader_pool import History, decide
from scripts.verify_pool_choice import best

FIRST = dict(
    recipient="Audit_7",
    dataset="mhealth",
    csv="",
    drop="8",
    lost="6",
    blocked="",
    protect="1",
    cap="1",
)
SECOND = dict(FIRST, lost="8")


def issue(db, fields):
    p = db.handle("prepare", fields)
    assert p["status"] == "READY" and "packet" not in p
    return db.handle("issue", dict(fields, revision=p["revision"]))


def test_reassignment_after_restart(tmp_path):
    file = tmp_path / "private.db"
    first = Ledger(file)
    preview = first.handle("prepare", SECOND)
    old = issue(first, FIRST)
    second = Ledger(file)
    with pytest.raises(Changed):
        second.handle("issue", dict(SECOND, revision=preview["revision"]))
    p = second.handle("prepare", dict(SECOND, recipient=" audit_7 "))
    assert p["naive"] == list(range(1, 8)) and p["pooled"] == [4]
    assert p["history"]["count"] == 1 and p["plan"]["read"] == 346
    assert p["standalone"]["read"] == 343 and p["adjusted"]
    new = issue(second, SECOND)
    assert EXPLICIT in new["packet"] and new["history"]["count"] == 2
    assert issue(second, SECOND)["duplicate"]

    def recover(item):
        return read_packet(item["packet"].encode(), item["digest"])

    assert recover(old)["model"] == recover(new)["model"]
    assert second.handle("prepare", dict(SECOND, lost="1", cap="8"))["status"] == "LIMIT"
    assert second.handle("prepare", dict(SECOND, drop="2,8"))["status"] == "DIFFERENCE"
    assert second.handle("prepare", dict(SECOND, drop="4,8"))["status"] == "ALREADY"
    assert second.handle("prepare", dict(SECOND, drop="1"))["status"] == "REINSTATE"
    assert second.handle("prepare", dict(SECOND, recipient="other"))["history"]["count"] == 0
    assert b"Audit_7" not in file.read_bytes() and b"payload" not in file.read_bytes()
    for item, fmt in ((new, "erasemap.reader.v1"), (old, EXPLICIT)):
        doc = json.loads(item["packet"])
        doc["schema"] = fmt
        body = canonical_json(doc)
        with pytest.raises(ValueError):
            read_packet(body, pin(body))


def test_only_one_writer(tmp_path):
    db = Ledger(tmp_path / "a.db")
    stale = [dict(q, revision=db.handle("prepare", q)["revision"]) for q in [FIRST, SECOND]]

    def send(args):
        try:
            return db.handle("issue", args)["history"]["count"]
        except Changed:
            return 0

    with ThreadPoolExecutor(2) as executor:
        assert sorted(executor.map(send, stale)) == [0, 1]
    r = db.handle("prepare", dict(SECOND, drop="2,8"))
    with pytest.raises(Changed):
        db.handle("issue", dict(SECOND, drop="2,8", revision=r["revision"]))


def test_import_older_packets_and_conflict(tmp_path):
    db = Ledger(tmp_path / "a.db")

    def fields(q):
        item = prepare({k: v for k, v in q.items() if k != "recipient"})
        return {k: q[k] for k in ("dataset", "csv", "recipient")} | {
            k: item[k] for k in ("packet", "digest")
        }

    a = fields(FIRST)
    with pytest.raises(ValueError):
        db.handle("import", dict(a, digest="0" * 64))
    with pytest.raises(Changed):
        db.handle("import", dict(a, dataset="har"))
    assert not db.handle("import", a)["violation"]
    assert db.handle("import", a)["duplicate"]
    r = db.handle("import", fields(SECOND))
    assert r["violation"] and r["history"]["exposed"] == list(range(1, 8))
    assert db.handle("prepare", FIRST)["status"] == "ALREADY"
    assert db.handle("example", {"case": "lost"})["after"] == [4]
    assert demonstration("delete")["status"] == "DIFFERENCE"
    assert demonstration("stopped")["status"] == "LIMIT"
    with pytest.raises(ValueError):
        demonstration("arbitrary")
    for name in ("", "someone else", "a" * 41):
        with pytest.raises(ValueError):
            recipient_key(name)
    assert recipient_key("Алия") == recipient_key("алия")


def test_no_silent_restart(tmp_path):
    file = tmp_path / "file"
    db = Ledger(file)
    with pytest.raises(ValueError):
        db.handle("prepare", dict(FIRST, drop=""))
    text = "owner,class,x1\n" + "".join(f"{i},{i % 2 + 1},{i}\n" for i in range(1, 11))
    args = dict(FIRST, dataset="csv", csv=text)
    issue(db, args)
    with pytest.raises(Changed):
        db.handle("prepare", dict(args, csv=text.replace("1,2,1\n", "1,2,8\n")))
    with closing(sqlite3.connect(file)) as conn, conn:
        conn.execute("UPDATE releases SET state='{}'")
    with pytest.raises(LedgerError):
        db.handle("prepare", args)
    with closing(sqlite3.connect(file)) as conn, conn:
        conn.execute("DELETE FROM releases")
    with pytest.raises(LedgerError):
        db.handle("prepare", args)
    file.write_bytes(b"")
    with pytest.raises(LedgerError):
        db.handle("prepare", args)


def test_multi_step_randomized():
    rng = Random(15038)
    q = request(public("emg"), (0,), (), (), True, 1)
    count = 0
    for _ in range(65):
        prior = History()
        drop = (rng.randrange(8),)
        for _step in range(5):
            other = [i for i in range(8) if i not in drop]
            if len(drop) == 1 and rng.random() < 0.25:
                drop = tuple(sorted(drop + tuple(rng.sample(other, 2))))
                other = [i for i in other if i not in drop]
            lost = tuple(sorted(rng.sample(range(8), rng.randrange(4))))
            blocked = tuple(sorted(rng.sample(other, rng.randrange(3))))
            req = replace(
                q,
                drop=drop,
                lost=lost,
                blocked=blocked,
                protect=bool(rng.randrange(2)),
                cap=rng.randrange(9),
            )
            d = decide(req, prior)
            cap = min(prior.cap, req.cap)
            protected = set(prior.protected) | set(drop) | (set(blocked) if req.protect else set())
            expected = best(
                q.order,
                q.counts,
                drop,
                lost,
                tuple(set(blocked) | set(prior.blocked)),
                prior.files,
                prior.raw,
                tuple(protected),
                cap,
            )
            assert expected == d.point
            if d.choice:
                prior = prior.add(req, d.choice)
                assert prior.seen(q.order) == d.after
                count += 1
    assert count > 60
    data = public("emg")
    body = publish(q, data)
    assert parse(body, pin(body))[0] == q


def test_dominated_in_isolation_and_deleted_ledger(tmp_path):
    data = public("mhealth")
    q = request(data, (0,), (1,), (), True, 1)
    r = replace(q, drop=(0, 2, 4), lost=())
    d = decide(r, History().add(q, q.selected()))
    assert d.choice and d.choice.cost == 335 and r.selected().cost == 315
    assert d.choice.point not in {a.point for a in r.options()}
    assert d.after == (6,)
    file = tmp_path / "history.sqlite"
    db = Ledger(file)
    issue(db, FIRST)
    file.rename(tmp_path / "relocated.sqlite")
    with pytest.raises(LedgerError):
        db.handle("prepare", SECOND)
    assert not file.exists()
    with pytest.raises(LedgerError):
        Ledger(file).handle("prepare", SECOND)
    assert not file.exists()
    (tmp_path / "relocated.sqlite").rename(file)
    db.marker.write_bytes(b"0000")
    with pytest.raises(LedgerError):
        Ledger(file).handle("prepare", SECOND)
