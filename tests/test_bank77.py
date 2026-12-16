import copy
import json

import pytest

from erasemap.cli import main as cli
from erasemap.replay_audit import compare
from scripts.audit_bank77 import REPORTS, main, metrics, pair, unique


def load(name):
    return json.loads((REPORTS / (name + ".json")).read_bytes(), object_pairs_hook=unique)


def test_archives_and_complete_summary():
    summary = main(REPORTS)
    assert summary == load("summary")
    assert [r["different"] for r in summary] == [60, 90, 90]
    assert [r["different_next"] for r in summary] == [51, 74, 85]
    assert [r["repair"]["correct"] for r in summary] == [2600, 2596, 2588]
    for r in summary:
        assert r["repair"]["n"] == 3080 and r["repair_clean_test"]["n"] == 3070
        assert len(r["repair"]["per_label_correct"]) == 77
        assert not r["checkpoint"] and not r["now"] and not r["after"]
        assert r["stale_gap"] > 0 and r["stale_changes"] > 0


def test_cli_does_not_claim_success_on_drift(capsys):
    a, b = [str(REPORTS / f"{name}-13.json") for name in ("repair", "refit")]
    assert cli(["compare-replay", a, b]) == 3
    v = json.loads(capsys.readouterr().out)
    assert v["status"] == "BASELINE_DRIFT"
    assert v["changed_predictions"] == {"now": 60, "next": 51}


def test_same_predictions_do_not_guarantee_replay():
    a = load("repair-37")
    b = copy.deepcopy(a)
    b["arm"] = "refit"
    assert compare(a, b)["status"] == "MATCH"
    b["next"]["optimizer"] = "1" * 64
    assert compare(a, b)["status"] == "RESUME_MISMATCH"
    b["now"]["optimizer"] = "2" * 64
    assert compare(a, b)["status"] == "REPAIR_MISMATCH"
    b["checkpoint"]["weights"] = "3" * 64
    assert compare(a, b)["status"] == "BASELINE_DRIFT"
    del b["next"]["weights"]
    with pytest.raises(KeyError):
        compare(a, b)


@pytest.mark.parametrize("bad", ["schedule", "excluded", "overlap_ids", "continuation"])
def test_equal_bad_inputs_still_rejected(bad):
    a, b = load("repair-13"), load("refit-13")
    a["common"][bad] = b["common"][bad] = [] if bad != "schedule" else "0" * 64
    with pytest.raises(ValueError):
        pair(a, b, load("source"), 13)


def test_duplicate_and_invalid_prediction():
    with pytest.raises(ValueError):
        json.loads('{"a":1,"a":2}', object_pairs_hook=unique)
    labels = list(range(77))
    assert metrics(labels, labels)["macro_f1"] == 1
    for invalid in ([], [True] * 77, [77] * 77):
        with pytest.raises(ValueError):
            metrics(labels, invalid)
    with pytest.raises(ValueError):
        metrics(labels, labels, {0})
