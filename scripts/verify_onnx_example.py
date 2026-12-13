"""Cross-check an exported ONNX example against the archived data, with stdlib only."""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from statistics import mean
from typing import Any


def _expect(condition: bool, description: str) -> None:
    if not condition:
        raise ValueError(description)


def _unique(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(items)
    _expect(len(items) == len(result), "Повторяющийся ключ.")
    return result


def _read(path: Path) -> dict[str, Any]:
    _expect(path.stat().st_size < 256 * 1024, "Слишком большой отчёт.")
    data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique)
    if not isinstance(data, dict):
        raise ValueError("Ожидался объект JSON.")
    return data


def _predict(rows: list[tuple[str, int, int, int]], working: bool) -> list[float]:
    # Direct sums for the penalized linear fit. No project predictor or ONNX engine.
    samples = [
        ((year - 2010) / 10, 100 * (current - previous) / previous)
        for country, year, previous, current in rows
        if not working or country != "KAZ"
    ]
    _expect(len(samples) == (76 if working else 95), "Изменились обучающие данные.")
    x, y = zip(*samples, strict=True)
    x0, y0 = mean(x), mean(y)
    slope = math.fsum((u - x0) * (v - y0) for u, v in samples) / (
        1 + math.fsum((u - x0) ** 2 for u in x)
    )
    return [y0 + slope * ((year - 2010) / 10 - x0) for year in (2021, 2022, 2023, 2024, 2020)]


def verify(report: Path, models: Path, database: Path) -> float:
    data, ref = _read(report), _read(models / "reference.json")
    original = "6c3f1d89b7171128e94011ff6d74b77aa681e98cb76692ee90e0b3947f5a711b"
    _expect(sha256(database.read_bytes()).hexdigest() == original, "Изменился архив населения.")
    _expect(
        ref["population_sha256"] == original == data["reference"]["populationSha256"],
        "Источник данных не совпадает.",
    )
    uri = database.resolve().as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        training = db.execute(
            "SELECT b.country_code, b.year, a.population, b.population "
            "FROM population a JOIN population b "
            "ON a.country_code=b.country_code AND b.year=a.year+1 "
            "WHERE b.year BETWEEN 2001 AND 2019 ORDER BY b.country_code, b.year"
        ).fetchall()
    approved = [
        "9b4c013b105ad1a52d309dc7dc18e9c5d32af6514b8ed50074ecb760e6118f57",
        "73c97ff614630482127a565540e6666bd44ba46bf658bf04e645338b1321b963",
    ]
    errors: list[float] = []
    _expect(len(data["rows"]) == 5 and len(data["hashes"]) == 2, "Нужен полный отчёт.")
    for j, name in enumerate(("working", "archive")):
        digest = sha256((models / (name + ".onnx")).read_bytes()).hexdigest()
        _expect(
            data["hashes"][j] == digest == approved[j] == ref["models"][name]["sha256"],
            "Изменился файл модели или порядок версий.",
        )
        for row, expected in zip(data["rows"], _predict(training, j == 0), strict=True):
            value = row[name]
            _expect(type(value) in (float, int) and math.isfinite(value), "Некорректный ответ.")
            errors.append(abs(value - expected))
    error = max(errors)
    _expect(error <= 1e-6, "Прогнозы отличаются от расчёта по открытым данным.")
    _expect(
        data["reference"]["checked"] == 10
        and data["reference"]["tolerance"] == 1e-6
        and math.isclose(data["reference"]["maxError"], error, abs_tol=1e-12),
        "Неверная оценка расхождения.",
    )
    for i, row in enumerate(data["rows"]):
        control = i == 4
        _expect(
            row["role"] == ("control" if control else "target")
            and row["rule"] == ("min" if control else "max")
            and row["index"] == (1 if control else i + 1)
            and row["threshold"] == (0 if control else 2.45)
            and row["workingMatch"] is (i != 3)
            and row["archiveMatch"] is True,
            "Изменились условия или результаты тестов.",
        )
    expected_fields = {
        "schema": "erasemap.onnx.v1",
        "demo": True,
        "kind": "onnx",
        "subject": "KAZ",
        "column": 1,
        "features": 1,
        "stable": True,
        "controlsPassed": 1,
        "controlsTotal": 1,
        "targets": 4,
        "workingHits": 3,
        "archiveHits": 4,
        "changed": 4,
        "archiveOnly": 1,
        "issue": None,
        "status": "RETURN_DETECTED",
        "runtime": "1.31.1",
        "thresholdChecks": [
            {"threshold": 2.4, "count": 2},
            {"threshold": 2.45, "count": 1},
            {"threshold": 2.5, "count": 0},
        ],
    }
    for key, value in expected_fields.items():
        _expect(
            json.dumps(data[key], sort_keys=True) == json.dumps(value, sort_keys=True),
            f"Расхождение поля {key}.",
        )
    return error


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    root = Path(__file__).resolve().parents[1]
    parser.add_argument("report", type=Path)
    parser.add_argument("--models", type=Path, default=root / "examples/onnx")
    parser.add_argument("--population", type=Path, default=root / "population/population.sqlite")
    args = parser.parse_args()
    try:
        error = verify(args.report, args.models, args.population)
    except (
        OSError,
        sqlite3.Error,
        LookupError,
        TypeError,
        ArithmeticError,
        ValueError,
        RecursionError,
    ):
        parser.exit(1, "Ошибка сверки. Проверьте данные, модели и отчёт.\n")
    print(f"Сверено 10 прогнозов и 3 порога. Максимальное расхождение {error:.3g} п. п.")


if __name__ == "__main__":
    main()
