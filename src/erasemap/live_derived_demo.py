"""Run repeatable before/after checks on derivatives of the open population data."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from math import log2
from statistics import mean
from typing import Any

from erasemap.live_recovery_demo import PopulationRecord
from erasemap.live_stores import StoreError

_NEIGHBORS = 3
_TRAIN_END = 2019
_RIDGE_PENALTY = 1.0


def _nearest(db: sqlite3.Connection, x: float, y: float) -> list[tuple[str, int, float]]:
    # The R*Tree prunes the search region. Rank using the original coordinates
    # because the bounding boxes stored in R*Tree use outward-rounded floats.
    radius = 0.125
    k = min(_NEIGHBORS, db.execute("SELECT count(*) FROM points").fetchone()[0])
    while k:
        rows = db.execute(
            """
            SELECT code, year, (x - :x) * (x - :x) + (y - :y) * (y - :y) AS distance2
            FROM spatial JOIN points USING (id)
            WHERE x_min <= :x + :r AND x_max >= :x - :r
              AND y_min <= :y + :r AND y_max >= :y - :r
              AND distance2 <= :r * :r
            ORDER BY distance2, code, year LIMIT :k
            """,
            {"x": x, "y": y, "r": radius, "k": k},
        ).fetchall()
        if len(rows) == k:
            return rows
        radius *= 2
    return []


def _vector_stage(
    db: sqlite3.Connection, subject: str, queries: list[tuple[int, float, float]]
) -> dict[str, Any]:
    hits = [(year, _nearest(db, x, y)) for year, x, y in queries]
    points, targets = db.execute(
        "SELECT count(*), count(*) FILTER (WHERE code = ?) FROM spatial JOIN points USING (id)",
        (subject,),
    ).fetchone()
    return {
        "points": points,
        "target_points": targets,
        "queries_with_target_hits": sum(
            any(code == subject for code, _, _ in neighbors) for _, neighbors in hits
        ),
        "queries": len(hits),
        "latest_neighbors": [
            {"country": code, "year": year, "distance": distance2**0.5}
            for code, year, distance2 in hits[-1][1]
        ],
    }


def vector_comparison(
    subject: str, before: list[PopulationRecord], after: list[PopulationRecord]
) -> dict[str, Any]:
    records = [
        (code, year, (year - 2000) / 20, log2(population / 1_000_000))
        for code, year, population in before
    ]
    queries = [(year, x, y) for code, year, x, y in records if code == subject]
    expected = {(code, year) for code, year, _ in after}
    if not queries or not expected:
        raise StoreError("Not enough retained data for the comparison.")
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute(
            "CREATE TABLE points (id INTEGER PRIMARY KEY, code TEXT, year INT, x REAL, y REAL)"
        )
        try:
            db.execute("CREATE VIRTUAL TABLE spatial USING rtree(id, x_min, x_max, y_min, y_max)")
        except sqlite3.OperationalError:
            raise StoreError("This SQLite build does not support R*Tree.") from None
        db.executemany("INSERT INTO points(code, year, x, y) VALUES (?, ?, ?, ?)", records)
        db.execute("INSERT INTO spatial SELECT id, x, x, y, y FROM points")
        initial = _vector_stage(db, subject, queries)
        stale = _vector_stage(db, subject, queries)
        db.execute(
            "DELETE FROM spatial WHERE id IN (SELECT id FROM points WHERE code = ?)",
            (subject,),
        )
        db.execute("DELETE FROM points WHERE code = ?", (subject,))
        updated = _vector_stage(db, subject, queries)
        indexed = set(db.execute("SELECT code, year FROM spatial JOIN points USING (id)"))
        if indexed != expected or updated["target_points"] or updated["queries_with_target_hits"]:
            raise StoreError("Vector verification found inconsistent results.")
    targets = len(queries)
    return {
        "subject": subject,
        "engine": "SQLite R*Tree",
        "neighbors": _NEIGHBORS,
        "latest_query_year": queries[-1][0],
        "before": {"source_rows": targets, **initial},
        "stale": {"source_rows": 0, **stale},
        "after": {"source_rows": 0, **updated},
    }


def _growth(records: list[PopulationRecord]) -> list[tuple[str, int, float]]:
    populations = {(code, year): value for code, year, value in records}
    return [
        (code, year, 100 * (value / populations[code, year - 1] - 1))
        for code, year, value in records
        if (code, year - 1) in populations
    ]


def _predictor(year: int) -> float:
    return (year - 2010) / 10


def _fit(train: list[tuple[str, int, float]]) -> tuple[float, float]:
    """Fit an intercept and a ridge-regularized slope using centered data."""
    x_mean = mean(_predictor(year) for _, year, _ in train)
    y_mean = mean(growth for _, _, growth in train)
    centered = [(_predictor(year) - x_mean, growth - y_mean) for _, year, growth in train]
    slope = sum(x * y for x, y in centered) / (sum(x * x for x, _ in centered) + _RIDGE_PENALTY)
    return y_mean - slope * x_mean, slope


def model_comparison(
    subject: str, before: list[PopulationRecord], after: list[PopulationRecord]
) -> dict[str, Any]:
    samples = _growth(before)
    initial = [sample for sample in samples if sample[1] <= _TRAIN_END]
    retained = [sample for sample in _growth(after) if sample[1] <= _TRAIN_END]
    target_test = [
        (year, value) for code, year, value in samples if year > _TRAIN_END and code == subject
    ]
    control_test = [
        (year, value) for code, year, value in samples if year > _TRAIN_END and code != subject
    ]
    target_count = sum(code == subject for code, _, _ in initial)
    if not (target_count and retained and target_test and control_test):
        raise StoreError("Not enough training or evaluation data for the comparison.")
    if retained != [sample for sample in initial if sample[0] != subject]:
        raise StoreError("Model comparison found inconsistent training data.")
    original_fit = _fit(initial)
    retrained_fit = _fit(retained)

    def evaluate(fit: tuple[float, float], training_rows: int, targets: int) -> dict[str, Any]:
        intercept, slope = fit
        forecasts = [intercept + slope * _predictor(year) for year, _ in target_test]
        return {
            "training_rows": training_rows,
            "target_training_rows": targets,
            "control_mae": mean(
                abs(intercept + slope * _predictor(year) - value) for year, value in control_test
            ),
            "predictions": forecasts,
            "fit": {"intercept": intercept, "slope": slope},
        }

    original = evaluate(original_fit, len(initial), target_count)
    stale = evaluate(original_fit, len(initial), target_count)
    retrained = evaluate(retrained_fit, len(retained), 0)
    return {
        "subject": subject,
        "method": "ridge regression of annual population growth on year",
        "ridge_penalty": _RIDGE_PENALTY,
        "training_years": [min(year for _, year, _ in initial), _TRAIN_END],
        "control_test_rows": len(control_test),
        "target_test": [{"year": year, "actual": value} for year, value in target_test],
        "mean_absolute_delta": mean(
            abs(a - b)
            for a, b in zip(original["predictions"], retrained["predictions"], strict=True)
        ),
        "before": original,
        "stale": stale,
        "after": retrained,
    }
