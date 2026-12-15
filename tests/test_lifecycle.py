import sqlite3
import sys
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
from itertools import chain

import pytest

from erasemap.continuation import ATOL, Checkpoint, Study, summarize
from erasemap.ridge_state import gap
from experiments import run_lifecycle as lifecycle
from experiments.run_continuation import BASE, read_json

RESULTS = BASE / "results"
REPORT = RESULTS / "lifecycle.json"


def test_saved_timings_and_one_replay_per_method(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["run_lifecycle.py", "--check", str(REPORT)])
    lifecycle.main()
    report = read_json(REPORT)
    assert report["runs_per_method"] == len(report["trials"]) == 6
    assert report["inputs"]["subject"] == 1
    assert report["inputs"]["update"] == 30
    case = read_json(RESULTS / "continuation-v1.json")["cases"][0]
    assert case["deleted"] == [1]
    result = report["common_outcome"]
    assert (
        result["rows"]
        == case["rows"]
        == {"before": 347, "after": 0, "restored": 347, "protected": 0, "retained": 6622}
    )
    assert result["test_windows"] == 2947 and result["update_rows"] == 383
    assert result["forks"] == 20
    for stage in ("clean", "continued"):
        assert result[stage] == case[stage]["digest"]
    for stage in ("live", "replay"):
        checks = result[stage]
        assert checks["exact_state"] and checks["exact_next_state"]
        assert checks["changed_labels"] == checks["next_changed_labels"] == 0
        assert max(checks["weight_gap"], checks["next_weight_gap"]) <= ATOL
        assert checks["pair"] == "NO_SIGNAL" and not checks["basis"]["failed"]


def test_stale_resume_with_clean_weights_fails_and_reference_matches_local_svd():
    study = Study()
    kept = tuple(row for owner, rows in study.data.people.items() if owner != 1 for row in rows)
    now = Checkpoint.fit(summarize(kept))
    future = Checkpoint.fit(summarize(chain(kept, study.data.update)))
    reference = RESULTS / "har-svd-coefficients.json"
    meta = read_json(RESULTS / "har-svd.json")
    assert sha256(reference.read_bytes()).hexdigest() == meta["local_reference_sha256"]
    case = read_json(reference)["cases"][0]
    assert case["deleted"] == [1]
    for stage, model in (("clean", now), ("continued", future)):
        assert case[stage]["n"] == model.state.count
        assert gap(case[stage]["weights"], model.served) <= ATOL
    stale = replace(now, state=study.original)
    with pytest.raises(ValueError, match="replay differs"):
        lifecycle.verify(study, now, future, now, stale)


def test_row_checks_reject_equal_count_corruption():
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE windows(id, owner, sample)")
        db.execute("INSERT INTO windows VALUES(348,3,'altered')")
        with pytest.raises(ValueError, match="SQLite rows"):
            lifecycle.check_rows(db, [(348, 3, "expected")])


def test_invalid_or_incomplete_timings_rejected():
    trials = read_json(REPORT)["trials"]
    with pytest.raises(ValueError):
        lifecycle.summarize_times(trials[:-1])
    ns = trials[0]["ns"]["cached"]
    ns["end_to_end"] += 1
    with pytest.raises(ValueError, match="Inconsistent"):
        lifecycle.summarize_times(trials)
    ns["end_to_end"] = True
    with pytest.raises(ValueError, match="Invalid timing"):
        lifecycle.summarize_times(trials)


def test_existing_result_refused_before_running(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["run_lifecycle.py", "--write", str(REPORT)])
    monkeypatch.setattr(lifecycle, "run", lambda: pytest.fail("Unexpected measurement"))
    with pytest.raises(SystemExit) as error:
        lifecycle.main()
    assert error.value.code == 2
