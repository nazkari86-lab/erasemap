import pytest

from erasemap.publication import schedule
from scripts.verify_plan import check, examples, oracle


def test_missing_actions_and_replaced_order_do_not_pass():
    x = {"old": [[8, 6]], "clean": [[4, 2]], "k": 1}
    p = schedule(**x)
    assert oracle(x, p)["required"] == 1
    for g in [[], [[0], [1]], [[0, 1]], [[1], [0], [0]]]:
        with pytest.raises(ValueError):
            oracle(x, dict(p, groups=g))


def test_challenge_requires_cases_and_unique_ids():
    c = next(examples())
    for cases in ([], [c, c]):
        with pytest.raises(ValueError):
            check(cases)


def test_diagnostic_cases():
    result = check(list(examples()))
    assert result["cases"] == 160 and result["multi"] >= 40 and result["vulnerable"] > 0
