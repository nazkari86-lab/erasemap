"""Adversarial report checks with no ML stack or network."""

import copy
import json

import pytest

from scripts import check_scale16 as audit


@pytest.fixture(scope="module")
def data():
    return json.loads((audit.D / "smol-Darwin.json").read_bytes())


def test_offline_counts(data):
    rows = audit.validate(data)
    assert len(rows) == 54
    assert all(r[14] == 0 and len(r) == len(audit.HEADER) for r in rows)
    assert sum(r[7] == 0 and r[4:6] == ["now", "test"] for r in rows) == 3


@pytest.mark.parametrize(
    "what",
    [
        "empty",
        "omit",
        "cut",
        "ids",
        "adam",
        "control",
        "prediction",
        "pins",
        "quota",
        "seed",
        "unchanged",
        "reference",
    ],
)
def test_corruption(data, what):
    d = copy.deepcopy(data)
    run = d["runs"][0]
    case = run["cases"]["single"]
    arms = case["arms"]
    if what == "empty":
        d["answers"].clear()
    if what == "omit":
        del run["cases"]["global"]
    if what == "cut":
        case["cut"] = case["first"] + 1
    if what == "ids":
        case["extra"][0] = case["gone"][0]
    if what == "adam":
        arms["repair"]["now"]["adam"] = arms["before"]["now"]["adam"]
    if what == "control":
        arms["stale"]["next"] = arms["refit"]["next"]
    if what == "prediction":
        d["answers"][arms["refit"]["now"]["logits"]]["pred"][0] = 77
    if what == "pins":
        d["meta"]["weights"]["revision"] = "x"
    if what == "quota":
        run["plan"]["servers"][0] = []
    if what == "seed":
        d["runs"].pop()
    if what == "unchanged":
        run["initial"]["weights"][0] = arms["repair"]["now"]["weights"][0]
    if what == "reference":
        case["reference"]["adam"] = "0" * 64
    with pytest.raises((KeyError, ValueError)):
        audit.validate(d)


def test_image_permutation():
    labels = [y for y in range(10) for _ in range(8)]
    assert audit.image_controls([*labels, 2], labels, 0) == (8, 0, 80)
    assert audit.image_controls([0] * 81, labels, 0) == (8, 8, 0)


def test_every_single_row():
    report = json.loads((audit.D / "smol-all.json").read_bytes())
    rows = list(audit.single_trials(report, "smol"))
    assert len(rows) == 462
    assert sum(r[-1] > 0 for r in rows) == 202
    report["trials"][0]["clean"]["pred"][0] = 200
    with pytest.raises(ValueError):
        list(audit.single_trials(report, "smol"))
    del report["trials"][0]
    with pytest.raises(ValueError, match="missing row"):
        list(audit.single_trials(report, "smol"))


def test_reserved_sample_has_no_original_test_ids():
    from scripts.check_holdout import RULES, expected

    for name, (_, classes, n) in RULES.items():
        ids, labels = expected(name)
        earlier = {i for part, i, _ in audit.samples(name == "vlm") if part}
        assert len(set(ids)) == classes * n and set(ids).isdisjoint(earlier)
        assert all(labels.count(k) == n for k in range(classes))


def test_holdout_rejects_changed_method_and_old_data():
    from scripts.check_holdout import verify

    m = json.loads((audit.D / "smol-holdout.json").read_bytes())
    assert len(list(verify(m, "smol"))) == 9
    with pytest.raises(ValueError, match="frozen method"):
        list(verify(dict(m, field="h"), "smol"))
    m["inputs"][0]["ids"][0] = audit.samples(False)[-1][1]
    with pytest.raises(ValueError, match="new IDs"):
        list(verify(m, "smol"))
