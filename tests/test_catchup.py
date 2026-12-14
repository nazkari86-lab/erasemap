"""Negative controls for the trust boundary and complete recovery after a rollback."""

import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest

from erasemap.catchup import Catchup
from erasemap.catchup_study import run_catchup
from erasemap.neural_state import Network
from erasemap.release_journal import POLICY, Journal
from erasemap.resilient_replay import PARITY, Resilient
from erasemap.stream_archive import Unverified
from erasemap.stream_data import Data
from experiments.catchup_metrics import summarize
from experiments.run_catchup import REPORT, check_costs
from experiments.run_continuation import read_json


@pytest.fixture
def lab(tmp_path):
    owners = tuple(range(1, 21))
    parts = {(p, s): ((p % 6, (p * 0.012 + s * 0.1,) * 18),) for p in owners for s in (1, 2)}
    data = Data("small", "fixture", owners, parts, parts[1, 1])
    run = Resilient(data, 17, POLICY)
    db = Journal(tmp_path / "head.db", data, 17)
    root = db.initialize(run.signer.public_key())
    first = run.advance()
    zero = db.publish(root, first)
    new = run.advance(first.archive, 1)
    return db, run, root, zero, first, new


def test_on_disk_reopen_and_complete_rollback(lab, tmp_path):
    db, run, _, zero, first, new = lab
    copy = replace(db, path=tmp_path / "rolled.db")
    copy.path.write_bytes(db.path.read_bytes())
    current = db.publish(zero, new, 1)
    reopened = replace(db)
    assert reopened.predict(current, 1, new.state)
    with pytest.raises(Unverified):
        reopened.predict(current, 0, first.state)
    with pytest.raises(Unverified):
        reopened.predict(current, 1, first.state)
    with pytest.raises(Unverified):
        reopened.predict(current, True, new.state)
    with pytest.raises(Unverified):
        copy.predict(current, 0, first.state)
    assert copy.predict(zero, 0, first.state)
    with pytest.raises(Unverified):
        reopened.read(zero)
    with pytest.raises(FileExistsError):
        reopened.initialize(run.signer.public_key())
    with pytest.raises(Unverified):
        reopened.publish(zero, new, 1)


@pytest.mark.parametrize("failure", ["gone", "truncated", "replaced", "extra", "mutated"])
def test_journal_unavailable_or_wrong(lab, failure):
    db, _, _, zero, _, new = lab
    pin = db.publish(zero, new, 1)
    if failure == "gone":
        db = replace(db, path=db.path.parent / "unknown.db")
    elif failure == "truncated":
        db.path.write_bytes(b"broken SQLite file")
    else:
        with sqlite3.connect(db.path) as conn:
            if failure == "extra":
                conn.execute("INSERT INTO releases VALUES(10, X'00')")
            elif failure == "replaced":
                conn.execute("UPDATE releases SET receipt=X'01' WHERE turn=0")
            else:
                conn.execute("DELETE FROM releases WHERE turn=1")
        conn.close()
    with pytest.raises(Unverified):
        db.predict(pin, 1, new.state)
    if failure == "gone":
        assert not db.path.exists()


def test_version_race_after_inference(lab, monkeypatch):
    db, _, _, zero, old, new = lab
    predict = Network.predict
    tick = []

    def change(net, rows):
        if not tick:
            tick.append(db.publish(zero, new, 1))
        return predict(net, rows)

    monkeypatch.setattr(Network, "predict", change)
    with pytest.raises(Unverified):
        db.predict(zero, 0, old.state)
    assert db.predict(tick[0], 1, new.state)


def test_signatures_eligibility_and_failures(lab):
    db, _, _, zero, first, new = lab
    for invalid in (
        replace(new, archive=new.archive.damage(PARITY, True)),
        replace(new, routes=first.routes),
        replace(new, state=first.state),
        replace(new, archive=replace(new.archive, signature=b"invalid")),
    ):
        with pytest.raises(Unverified):
            db.publish(zero, invalid, 1)
    with pytest.raises(Unverified):
        db.publish(zero, new, 2)
    pin = db.publish(zero, new, 1)
    with pytest.raises(Unverified):
        replace(db, seed=41).read(pin)
    with pytest.raises(Unverified):
        db.read(replace(pin, public=b"0"*32))
    with pytest.raises(Unverified):
        db.predict(pin, 1, new.state[1:])
    wrong = replace(new.state[0], velocity=first.state[0].velocity)
    with pytest.raises(Unverified):
        db.predict(pin, 1, (wrong, *new.state[1:]))
    for sources in (
        {1: new.archive}, {0: new.archive}, {-1: first.archive},
        {0: replace(first.archive, signature=b"")}, {False: first.archive},
    ):
        with pytest.raises(Unverified):
            Catchup(db, pin, sources)
    pool = Catchup(db, pin, {0: first.archive})
    assert pool.best(1).start[0] == 0
    key = max(k for k in first.archive.files if k[0] == 1)
    for damaged in (True, False):
        salvage = Catchup(db, pin, {0: first.archive.damage(key, damaged)})
        assert salvage.parts[0].repaired == key
        assert salvage.replay(salvage.best(1)) == new.state
    empty = Catchup(db, pin, {0: replace(first.archive, files={})})
    assert empty.best(1).sources == ()
    assert empty.replay(empty.best(0)) == new.state
    with pytest.raises(ValueError):
        pool.best(-1)
    with pytest.raises(Unverified):
        pool.replay(replace(pool.best(1), work=-1))


def test_reconstruct_all_subsets_and_reject_retired_plan(lab):
    db, run, _, pin, first, new = lab
    items = [first]
    pin = db.publish(pin, new, 1)
    for owner in (8, 15, 2, 9):
        previous = Catchup(db, pin, {i: x.archive for i, x in enumerate(items)})
        items.append(new)
        new = run.advance(new.archive, owner)
        pin = db.publish(pin, new, owner)
        with pytest.raises(Unverified):
            previous.replay(previous.best(1))
    history = Catchup(db, pin, {i: x.archive for i, x in enumerate(items)})
    assert history.diminishing_returns() and len(history.plans) == 32
    for versions, candidate in history.plans.items():
        assert history.best(len(versions)).work <= candidate.work
        assert history.replay(candidate) == new.state


def test_paired_experiment_with_synthetic_samples(lab, monkeypatch):
    db = lab[0]
    monkeypatch.setattr("erasemap.catchup_study.load_data", lambda _: db.data)
    with pytest.raises(ValueError):
        run_catchup("small", 0, 0)
    out = run_catchup("small", 17, 0)
    assert [len(r["sources"]) for r in out["rounds"]] == list(range(1, 6))
    for r in out["rounds"]:
        assert r["pooled"] <= r["best_two"] <= r["best_single"] <= r["steps"]
        assert r["journal_rollback_rejected"] and r["old_pin_admitted_old_state"]
        assert all(p["exact"] and p["rejected"] for p in r["sources"])
    with pytest.raises(ValueError):
        check_costs({"cases": [out]}, [])


def test_no_trust_on_empty(lab):
    db, run, root = lab[:3]
    fresh = replace(db, path=Path(db.path.parent) / "fresh.sqlite")
    with pytest.raises(ValueError):
        replace(fresh, seed=0).initialize(run.signer.public_key())
    assert fresh.initialize(run.signer.public_key()) == root
    with pytest.raises(Unverified):
        fresh.read(root)


def test_aggregate_denominators_and_missing_evidence():
    report = read_json(REPORT)
    combined = summarize(report)["all"]
    assert combined["releases"] == 240
    assert combined["by_lag"]["all"]["pairs"] == 720
    assert combined["subsets"] == 2976
    case = report["cases"][0]
    row = case["rounds"][0]
    row["sources"][0]["rejected"] = False
    with pytest.raises(ValueError, match="evidence"):
        summarize(report)
    row["sources"][0]["rejected"] = True
    row["best_single"] = -1
    with pytest.raises(ValueError, match="costs"):
        summarize(report)
    case["rounds"].pop()
    with pytest.raises(ValueError, match="target"):
        summarize(report)
    report["cases"].reverse()
    with pytest.raises(ValueError, match="series"):
        summarize(report)
