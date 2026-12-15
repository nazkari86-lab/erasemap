"""Read-only label audit on a fixed, explicitly ordered set of numeric inputs."""

from __future__ import annotations

import re
from dataclasses import asdict

from erasemap.gap_audit import assess, matched_pairs
from erasemap.label_pairs import Inputs, Label
from erasemap.live_external_audit import ModelTarget
from erasemap.live_label_audit import Reader, parse_inputs
from erasemap.live_stores import StoreError
from erasemap.proof_bundle import commitment
from erasemap.rank_replay import compare

FIELDS = ("inputs", "alternatives", "scope", "errors", "revision")


def parse_paths(text: str, width: int) -> list[list[int]]:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) > 255:
        raise ValueError("Too many alternatives")
    result = []
    for line in lines:
        cols = [s.strip() for s in line.split(",")]
        if len(cols) != width or any(re.fullmatch("[0-9]", s) is None for s in cols):
            raise ValueError("Invalid class sequence")
        result.append(list(map(int, cols)))
    return result


def _classes(values: tuple[Label, ...]) -> list[int]:
    if any(re.fullmatch("[0-9]", str(y)) is None for y in values):
        raise StoreError("Для этой проверки нужны номера классов от 0 до 9.")
    return [int(y) for y in values]


def _read(reader: Reader, inputs: Inputs) -> tuple[Label, ...]:
    first = reader(inputs)
    if reader(inputs[::-1])[::-1] != first:
        raise StoreError("Ответы модели изменились при повторе. Вывод не сделан.")
    return first


def compare_paths(
    targets: dict[str, ModelTarget], checkpoint: str, fields: dict[str, str], revision: str
) -> dict[str, object]:
    if (
        set(fields) != set(FIELDS)
        or not revision
        or fields["revision"] != revision
        or set(targets) != {"live", "restored"}
        or targets["live"].endpoint == targets["restored"].endpoint
    ):
        raise StoreError("Проверьте подключения двух версий и обновите панель.")
    try:
        inputs = parse_inputs(fields["inputs"])
        sampled = fields["scope"] in ("sample", "modes")
        parts = fields["alternatives"].split("|")
        if len(parts) != (2 if fields["scope"] == "modes" else 1):
            raise ValueError("Group mismatch")
        groups = [parse_paths(part, len(inputs)) for part in parts]
        if sampled and (min(map(len, groups)) < 19 or sum(map(len, groups)) > 255):
            raise StoreError(
                "Нужно минимум 19 отдельных запусков в каждой группе и до 255 в сумме."
            )
        paths = groups[0]
        if fields["scope"] not in ("complete", "open", "sample", "modes") or fields[
            "errors"
        ] not in ("0", "1"):
            raise ValueError("Invalid assumptions")
    except StoreError:
        raise
    except ValueError:
        raise StoreError(
            "Введите от 1 до 16 разных примеров одинаковой длины. Для каждого варианта "
            "укажите по одной цифре от 0 до 9 на пример через запятую. До 255 вариантов."
        ) from None
    live = Reader(targets["live"])
    restored = Reader(targets["restored"], checkpoint)
    baseline = _read(live, inputs)
    candidate = _read(restored, inputs)
    if type(baseline[0]) is not type(candidate[0]):
        raise StoreError("Модели используют разные типы классов.")
    matrix = [_classes(baseline), *paths]
    observed = _classes(candidate)
    if live.version == restored.version:
        raise StoreError("Версии моделей совпали. Выберите отдельную копию.")
    if sampled:
        # The operational model is not drawn from the calibration experiment.
        # Do not silently add its row or choose a regime by its proximity.
        return dict(
            schema="erasemap.live-rank.v1",
            live=live.version,
            copy=restored.version,
            input_digest=commitment(inputs),
            observed=observed,
            baseline=matrix[0],
            calibration=groups,
            tolerance=int(fields["errors"]),
            calls=live.calls + restored.calls,
            **compare(groups, observed, int(fields["errors"])),
        )
    complete = fields["scope"] == "complete"
    tolerance = int(fields["errors"])
    verdict = assess(observed, matrix, tolerance, complete=complete)
    return dict(
        schema="erasemap.live-gap.v2",
        pairs=matched_pairs(observed, matrix),
        live=live.version,
        copy=restored.version,
        input_digest=commitment(inputs),
        observed=observed,
        matrix=matrix,
        complete=complete,
        tolerance=tolerance,
        calls=live.calls + restored.calls,
        **asdict(verdict),
    )
