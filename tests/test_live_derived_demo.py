from __future__ import annotations

import pytest

from erasemap.live_derived_demo import model_comparison, vector_comparison
from erasemap.live_stores import StoreError


def test_vector_index_removes_points_and_still_returns_retained_neighbors() -> None:
    before = [("KAZ", 2024, 20_000_000), ("KGZ", 2024, 7_000_000), ("UZB", 2024, 36_000_000)]
    result = vector_comparison("KAZ", before, before[1:])
    assert result["stale"] == {**result["before"], "source_rows": 0}
    assert result["stale"]["queries_with_target_hits"] == 1
    assert result["after"]["target_points"] == result["after"]["queries_with_target_hits"] == 0
    assert result["after"]["points"] == 2
    assert [entry["country"] for entry in result["after"]["latest_neighbors"]] == ["UZB", "KGZ"]


def test_prediction_uses_fresh_fit_and_never_learns_from_test_years() -> None:
    retained = [("KGZ", year, 1_000_000) for year in range(2016, 2025)]
    target = [("KAZ", year, 1_000_000 * 2 ** (year - 2016)) for year in range(2016, 2025)]
    report = model_comparison("KAZ", target + retained, retained)
    assert report["before"] == report["stale"]
    assert report["before"]["training_rows"] == 6
    assert report["before"]["target_training_rows"] == 3
    assert report["after"]["training_rows"] == 3
    assert report["after"]["target_training_rows"] == 0
    assert report["before"]["predictions"] == [50.0] * 5
    assert report["after"]["predictions"] == [0.0] * 5
    assert report["mean_absolute_delta"] == 50.0
    assert report["after"]["control_mae"] == 0.0
    with pytest.raises(StoreError, match="training or evaluation"):
        model_comparison("KAZ", retained, retained)
