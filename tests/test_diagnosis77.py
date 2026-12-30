"""Reject controls which could otherwise hide replay drift or missing evidence."""

import pytest

from scripts import review_diagnosis77 as audit


def pair():
    path = audit.E / "transfer/linux/gru-71"
    return [audit.read(path / f"new-early-{arm}.json") for arm in ("repair", "refit")]


def test_original_mechanism_before_deletion():
    plan, rows = audit.design("old", "early", 71)
    assert plan["first"] + 1 == 177
    assert rows[172] == [7310]
    t = audit.read(audit.E / "trace/early71.json")
    assert t["trace"]["step"] == 173
    assert t["now"][0]["pred"] == t["now"][1]["pred"]
    assert t["now"][0]["weights"] != t["now"][1]["weights"]


@pytest.mark.parametrize("arm", ["weight_only", "undo_copy", "restored"])
def test_crossover_needs_both_directions(arm):
    test = audit.read(audit.E / "isolate/topics13.json")
    audit.crossover(test)
    test["measurements"][arm]["gradient"] = "2" * 64
    with pytest.raises(ValueError):
        audit.crossover(test)


@pytest.mark.parametrize("key", ["schedule", "excluded", "more", "cut", "changed"])
def test_shared_errors_are_not_agreement(key):
    a, b = pair()
    audit.compare("gru", "linux", "new", "early", 71, a, b)
    for record in (a, b):
        record[key] = dict(schedule="0" * 64, excluded=[7310], more=[7310], cut=0, changed=[1])[key]
    with pytest.raises(ValueError):
        audit.compare("gru", "linux", "new", "early", 71, a, b)


@pytest.mark.parametrize("key", ["stale_now", "stale_next"])
def test_control_cannot_be_copied_from_corrected_state(key):
    a, b = pair()
    a[key] = a[key.removeprefix("stale_")]
    with pytest.raises(ValueError):
        audit.validate_states(a, b)


def test_no_architecture_switch():
    from erasemap.replay_audit import compare

    folder = audit.ROOT / "random77/random-topics-13"
    a, b = [audit.read(folder / f"{k}.json") for k in ("repair", "refit")]
    a["experiment"] = {"model": "roberta", "threads": 4}
    with pytest.raises(ValueError, match="experiment"):
        compare(a, b)


def test_reviewer_seal_requires_all_reports(tmp_path):
    from scripts import blind_transfer77 as reviewer

    pin = "f" * 64
    with pytest.raises(ValueError, match="Incomplete"):
        reviewer.frozen(tmp_path, pin, "repair")
    for arch in reviewer.ARCHS:
        for mode, seed in reviewer.NEW:
            p = tmp_path / reviewer.path_for(arch, seed, mode, "repair")
            p.parent.mkdir(exist_ok=True, parents=True)
            p.write_text("report")
    locked = reviewer.frozen(tmp_path, pin, "repair")
    p.write_text("changed")
    assert reviewer.frozen(tmp_path, pin, "repair") != locked


def test_reviewer_cannot_replace_draw(tmp_path, monkeypatch):
    from scripts import blind_transfer77 as reviewer

    monkeypatch.setattr(reviewer, "version", lambda _: "test")
    folder = tmp_path / "sealed"
    key = reviewer.prepare(folder)
    draw = reviewer.unseal(folder, key)
    assert len(draw) == 64
    (folder / "draw.txt").write_text("1" * 64)
    with pytest.raises(ValueError, match="changed"):
        reviewer.unseal(folder, key)
    with pytest.raises(FileExistsError):
        reviewer.prepare(folder)


def test_different_hosts_are_ineligible():
    from erasemap.replay_audit import compare

    for seed, cut, status, now, later in audit.cross_host():
        a, b = (
            audit.read(audit.E / f"cross/bank-{arm}-{seed}/result.json")
            for arm in ("repair", "refit")
        )
        verdict = compare(a, b)
        assert cut == 504
        assert status == verdict["status"] == "BASELINE_DRIFT"
        assert verdict["changed_predictions"] == {"now": now, "next": later}
