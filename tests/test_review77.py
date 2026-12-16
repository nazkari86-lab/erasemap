import json
from pathlib import Path

import pytest

from experiments.history_bound import check, instance
from experiments.history_draw import NEW, OLD
from scripts import prove_prices as proof
from scripts.review77 import cases, digest, predict, score, stable


def test_loss_bound():
    assert check(2, 3, delta=0, exhaustive=True) == (3, 6, 1)
    assert check(3, 3, delta=1, exhaustive=True) == (4, 9, 1)
    assert [list(r) for r in proof.OLD] == OLD
    assert [list(r) for r in proof.NEW] == NEW


def test_standalone():
    packet = Path(__file__).resolve().parents[1] / "benchmark" / "review77"
    raw = (packet / "cases.json").read_bytes()
    answers = (packet / "plans.json").read_bytes()
    out = score(raw, answers, digest(raw), digest(answers))
    assert out == json.loads((packet / "report.json").read_bytes())
    assert out["orders"] == 217498 and out["unique"] == 540


def test_reviewer_requires_valid_trace_and_frozen_inputs():
    raw = stable([dict(id="a", **instance(2, 100))])
    pin = digest(raw)
    result = predict(raw, pin)
    assert score(raw, result, pin, digest(result))["records"][0]["cost"] == 101
    with pytest.raises(ValueError, match="Digest"):
        score(raw, result + b" ", pin, digest(result))
    with pytest.raises(ValueError, match="Digest"):
        predict(raw + b" ", pin)
    for k, v in [
        ("groups", []),
        ("cost", True),
        ("divert", []),
        ("direct", [0]),
        ("unknown", "OK"),
    ]:
        obj = json.loads(result)
        obj["plans"][0]["plan"][k] = v
        altered = stable(obj)
        with pytest.raises(ValueError, match="Invalid plan"):
            score(raw, altered, pin, digest(altered))


def test_possible_but_more_expensive():
    raw = stable([dict(id="a", **instance(2, 100))])
    pin = digest(raw)
    obj = json.loads(predict(raw, pin))
    obj["plans"][0]["plan"].update(
        groups=[[0], [1], [2], [3]], direct=[0, 3], divert=[1, 2], cost=200, optional_cost=200
    )
    altered = stable(obj)
    with pytest.raises(ValueError, match="Invalid plan"):
        score(raw, altered, pin, digest(altered))
    for value in [b"[]", b'[{"id":"a","id":"b"}]', stable([dict(id="a", **instance(4, 3))])]:
        with pytest.raises(ValueError):
            cases(value, digest(value))
