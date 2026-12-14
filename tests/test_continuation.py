from __future__ import annotations

from itertools import permutations
from pathlib import Path

import pytest

from erasemap.continuation import ATOL, TRAIN, Checkpoint, Study, progression, schedule, summarize
from erasemap.ridge_state import SCALE, ContinuationBasis, Statistics, gap, paired_probe
from experiments.run_continuation import BASE, check_vector, compare, read_json


def one_dim(*rows: tuple[int, int]) -> Statistics:
    return Statistics.from_rows(rows, 1, 2)


def test_count_balanced_directional_counterexample() -> None:
    # Change variance along axis 2 while preserving every class mean and class size.
    def state(offset: int) -> Statistics:
        return Statistics.from_rows(
            ((y, a, b) for y in (1, 2) for a in (-2500, 2500) for b in (-offset, offset)), 2, 2
        )

    clean, changed = state(5000), state(10000)
    assert clean.count == changed.count
    assert clean.fit() == changed.fit()
    assert paired_probe(clean, changed).status == "NO_SIGNAL"
    result = ContinuationBasis.build(clean).compare(changed, ATOL)
    assert result["first"] == 4
    assert result["failed"] == [4]


def test_different_records_can_be_indistinguishable_under_any_future_training() -> None:
    # Both triples have sum 0, sum of squares 14 in units of 0.1.
    left = one_dim((1, -3000), (1, 1000), (1, 2000), (2, 4500))
    right = one_dim((1, -2000), (1, -1000), (1, 3000), (2, 4500))
    assert left == right
    assert not ContinuationBasis.build(left).compare(right, ATOL)["failed"]
    assert (
        progression(served_ok=True, resumed_ok=True, state_ok=True, rows_ok=False, restored=True)[
            "status"
        ]
        == "DIFFERENT"
    )


def test_single_excess_bound_and_label_blindness() -> None:
    for x in (-SCALE, 0, SCALE):
        clean = one_dim((1, x), (2, x), (1, -x))
        for z in (-SCALE, -5, SCALE):
            extra = one_dim((1, z))
            for candidate in (clean.combine(extra), clean.combine(extra).combine(extra)):
                check = paired_probe(clean, candidate)
                assert check.deficit >= check.lower_bound - 1e-14
                assert check.status == "EXCESS_SIGNAL"
    clean = one_dim((1, -SCALE), (2, SCALE))
    switched = one_dim((2, -SCALE), (1, SCALE))
    assert paired_probe(clean, switched).status == "NO_SIGNAL"
    assert ContinuationBasis.build(clean).compare(switched, ATOL)["failed"]


def test_sql_restore_refit_and_exports() -> None:
    study = Study()
    result = study.run(1, 1)
    assert result["rows"] == dict(before=347, after=0, restored=347, protected=0, retained=6622)
    assert result["update_rows"] == 383 and result["test_windows"] == 2947
    items = result["comparisons"]
    for name in ("subtraction", "replay"):
        assert items[name]["status"] == "MATCH_WITHIN_TEST"
        assert not items[name]["basis"]["failed"]
    old = items["old"]
    assert old["changed_labels"] == 0 and old["next_changed_labels"] == 50
    assert old["witness"] == ["restore", "learn"]
    assert items["one"]["next_changed_labels"] == 0
    assert items["one"]["next_weight_gap"] > ATOL
    assert items["balanced"]["n"] == result["clean"]["n"]
    for key in ("old", "balanced", "one", "labels"):
        assert items[key]["status"] == "DIFFERENT"
        assert items[key]["basis"]["first"] == 1
    previous = read_json(BASE / "results/continuation-v1.json")["cases"][0]
    extension = read_json(BASE / "results/continuation-basis-v2.json")["cases"][0]
    for method, item in items.items():
        compare(extension["observations"][method], item.pop("basis"))
    assert result.pop("forks") == 20
    assert result.pop("extension") == "basis-v2"
    compare(previous, result)


def test_deletions_are_idempotent_and_commute() -> None:
    study = Study()
    subset = TRAIN[:3]
    kept = summarize(
        row for key, rows in study.data.people.items() if key not in subset for row in rows
    )
    for order in permutations(subset):
        checkpoint = Checkpoint.fit(study.original)
        for person in order:
            rows = study.data.people[person]
            checkpoint = checkpoint.erase(person, rows)
            assert checkpoint.erase(person, rows) is checkpoint
        assert checkpoint.state == kept
        assert checkpoint.served == kept.fit()
    assert schedule(29, 5) == (29, 1, 3, 5, 6)


def test_fail_closed() -> None:
    verdict = progression(
        served_ok=True, resumed_ok=None, state_ok=True, rows_ok=True, restored=True
    )
    assert verdict["status"] == "UNVERIFIED"
    for start, length in ((0, 1), (30, 1), (29, 6), (1, 0), (True, 1), (1, True)):
        with pytest.raises(ValueError):
            schedule(start, length)
    for args in ((), ((1, 10001),), ((0, 30),), ((True, 0),)):
        with pytest.raises(ValueError):
            one_dim(*args)
    only = one_dim((1, 0))
    with pytest.raises(ValueError):
        only.combine(only, subtract=True)
    with pytest.raises(ValueError):
        gap([[1.0]], [[float("nan")]])
    with pytest.raises(ValueError):
        ContinuationBasis.build(only).compare(only, float("inf"))


def test_tampered_report(tmp_path: Path) -> None:
    compare({"a": 0.0}, {"a": 0})
    for value in (True, False, 1, None, float("nan")):
        with pytest.raises(ValueError):
            compare({"a": 0.0}, {"a": value})
    target = tmp_path / "tampered.json"
    target.write_text('{"deleted":[1],"deleted":[3]}')
    with pytest.raises(ValueError, match="Duplicate JSON key"):
        read_json(target)


def test_each_feature_may_need_its_own_fork() -> None:
    def diagonal(changed: int) -> Statistics:
        return Statistics.from_rows(
            (
                (label, *(a if j == axis else 0 for j in range(18)))
                for axis in range(18)
                for label in (1, 2)
                for a in ([-SCALE, SCALE] if axis == changed else [-5000, 5000])
            ),
            18,
            2,
        )

    clean = diagonal(-1)
    challenge = ContinuationBasis.build(clean)
    for axis in range(18):
        altered = diagonal(axis)
        assert altered.fit() == clean.fit()
        assert challenge.compare(altered, ATOL)["failed"] == [axis + 3]


def test_invalid_qdrant_evidence() -> None:
    case = read_json(BASE / "results/continuation-v1.json")["cases"][0]
    with pytest.raises(ValueError):
        check_vector(
            case,
            dict(
                snapshot_sha256="a" * 64,
                commit="b" * 40,
                platform="linux/arm64",
                image="sha256:" + "c" * 64,
                checked_points=6969,
                observations={},
            ),
        )
