import shutil

import pytest

from scripts.blind77 import generate, verify


def _solver_required():
    if shutil.which("z3") is None:
        pytest.skip("standalone z3 CLI is unavailable")


def test_generator_is_seeded_and_returns_180_cases():
    first = generate("0123456789abcdef")
    assert first == generate("0123456789abcdef")
    assert len(first) == 180
    for case in first:
        assert set(case) == {"old", "clean", "costs", "k", "capacity"}
        assert len(case["old"]) == len(case["clean"]) == len(case["costs"])
        assert all(len(row) == len(case["old"][0]) for row in case["old"] + case["clean"])
        assert all(type(value) is int for row in case["old"] + case["clean"] for value in row)
        assert all(type(value) is int and value > 0 for value in case["costs"])


@pytest.mark.parametrize("seed", ["", "xyz", "0x12", 12])
def test_generator_rejects_non_hex_seed(seed):
    with pytest.raises(ValueError):
        generate(seed)


def test_verifier_accepts_safe_zero_diversion_plan():
    _solver_required()
    case = {
        "old": [[5, 1], [3, 2]],
        "clean": [[5, 4], [3, 1]],
        "costs": [4, 2],
        "k": 1,
        "capacity": 1,
    }
    plan = {"status": "OPTIMAL", "cost": 0, "direct": [0, 1], "divert": [], "groups": [[1]]}
    assert verify(case, plan) is None


def test_verifier_accepts_required_diversion_and_proves_optimality():
    _solver_required()
    case = {
        "old": [[2, 1]],
        "clean": [[1, 2]],
        "costs": [7],
        "k": 1,
        "capacity": 1,
    }
    plan = {"status": "OPTIMAL", "cost": 7, "direct": [], "divert": [0], "groups": [[1], [0]]}
    assert verify(case, plan) is None


def test_verifier_rejects_unsafe_group_boundary():
    case = {
        "old": [[2, 1]],
        "clean": [[1, 2]],
        "costs": [7],
        "k": 1,
        "capacity": 1,
    }
    plan = {"status": "OPTIMAL", "cost": 0, "direct": [0], "divert": [], "groups": [[0], [1]]}
    with pytest.raises(ValueError, match="top-k"):
        verify(case, plan)


@pytest.mark.parametrize("bad", [True, False])
def test_verifier_rejects_boolean_in_numeric_fields(bad):
    case = {"old": [[1, 0]], "clean": [[1, 2]], "costs": [1], "k": 1, "capacity": 1}
    plan = {"status": "OPTIMAL", "cost": bad, "direct": [0], "divert": [], "groups": [[1]]}
    with pytest.raises(ValueError):
        verify(case, plan)


def test_verifier_rejects_nonoptimal_plan():
    _solver_required()
    case = {"old": [[5, 1]], "clean": [[5, 3]], "costs": [7], "k": 1, "capacity": 1}
    plan = {"status": "OPTIMAL", "cost": 7, "direct": [], "divert": [0], "groups": [[1]]}
    with pytest.raises(ValueError, match="optimality"):
        verify(case, plan)
