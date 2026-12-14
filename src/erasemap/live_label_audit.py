"""Observe top-1 behavior of two authorised, already running prediction services."""

from __future__ import annotations

import math
import re
from typing import Any

from erasemap.label_pairs import Brackets, Inputs, Label, checked, valid_label
from erasemap.live_external_audit import ModelTarget, _service_json
from erasemap.live_stores import StoreError

FIELDS = ("pairs", "depth", "revision")


def parse_pairs(raw: str) -> Inputs:
    inputs = parse_inputs(raw)
    if len(inputs) % 2:
        raise ValueError("Expected pairs")
    return inputs


def parse_inputs(raw: str) -> Inputs:
    lines = [line for line in raw.splitlines() if line.strip()]
    if not 1 <= len(lines) <= 16:
        raise ValueError("Expected 1-16 vectors")
    result = []
    for line in lines:
        columns = line.split(",")
        if not 1 <= len(columns) <= 256 or any(not c.strip() or "_" in c for c in columns):
            raise ValueError("Invalid dimension")
        x = tuple(float(val) for val in columns)
        if not all(math.isfinite(v) and abs(v) <= 1e12 for v in x):
            raise ValueError("Invalid feature")
        result.append(x)
    if len({len(v) for v in result}) != 1 or len(set(result)) != len(lines):
        raise ValueError("Expect distinct vectors of same length")
    return tuple(result)


class Reader:
    def __init__(self, target: ModelTarget, expected: str = ""):
        self.target = target
        self.version = expected
        self.calls = 0
        self.inputs = 0

    def __call__(self, xs: Inputs) -> tuple[Label, ...]:
        result = _service_json(
            self.target.endpoint, "Authorization", self.target.key, {"inputs": xs}, timeout=5
        )
        self.calls += 1
        self.inputs += len(xs)
        version = result.get("model_version")
        labels = result.get("predictions")
        if (
            not isinstance(version, str)
            or not 1 <= len(version) <= 120
            or version.strip() != version
            or not all(c.isprintable() for c in version)
        ):
            raise StoreError("Сервис не сообщил корректную версию модели.")
        if self.version and version != self.version:
            raise StoreError("Версия модели изменилась. Сравнение прервано.")
        self.version = version
        if (
            not isinstance(labels, list)
            or len(labels) != len(xs)
            or not all(map(valid_label, labels))
            or len(set(map(type, labels))) != 1
        ):
            raise StoreError("Нужен один класс на вход. Верните целые числа или названия классов.")
        return tuple(labels)


def compare_labels(
    targets: dict[str, ModelTarget],
    checkpoint: str,
    fields: dict[str, str],
    revision: str,
    *,
    neighbours: bool = False,
) -> dict[str, object]:
    if not revision or fields["revision"] != revision:
        raise StoreError("Подключения изменились. Откройте панель заново.")
    if (
        set(targets) != {"live", "restored"}
        or targets["live"].endpoint == targets["restored"].endpoint
    ):
        raise StoreError("Подключите рабочую версию и отдельную копию модели.")
    if not re.fullmatch("4|8|12|16", fields["depth"]):
        raise StoreError("Выберите глубину проверки из списка.")
    depth = int(fields["depth"])
    try:
        anchors = parse_pairs(fields["pairs"])
    except ValueError:
        raise StoreError("Нужно от 1 до 8 пар разных числовых строк одинаковой длины.") from None

    live = Reader(targets["live"])
    copy = Reader(targets["restored"], checkpoint)
    initial = checked(live, anchors)
    if any(a == b for a, b in zip(initial[::2], initial[1::2], strict=True)):
        raise StoreError("Для каждой пары нужны разные классы рабочей модели.")
    n = len(anchors) // 2
    seg = Brackets(anchors, initial, (0,) * n)
    try:
        for _ in range(depth):
            seg = seg.refine(live)
    except StoreError:
        raise
    except ValueError:
        raise StoreError("Проверьте тип класса и точность исходных чисел.") from None
    # Repeat the entire evaluation in reverse order. Detect batch/index effects and drift.
    inputs = anchors + seg.points
    expected = initial + seg.labels
    if checked(live, inputs) != expected:
        raise StoreError("Рабочая модель дала разные ответы на одинаковые входы.")
    observed = checked(copy, inputs)
    if live.version == copy.version:
        raise StoreError("Версии моделей совпали. Выберите другую копию.")
    if type(expected[0]) is not type(observed[0]):
        raise StoreError("Модели используют разные типы классов.")
    rev = inputs[::-1]
    if checked(copy, rev)[::-1] != observed or checked(live, rev)[::-1] != expected:
        raise StoreError("Повторный запрос дал другие ответы. Сравнение прервано.")
    rows: list[dict[str, object]] = []
    for i, (a, b) in enumerate(zip(expected, observed, strict=True)):
        j = i % len(anchors)
        if a != b:
            rows.append(
                dict(
                    pair=j // 2 + 1,
                    side=j % 2,
                    synthetic=i >= len(anchors),
                    live=a,
                    copy=b,
                    numerator=seg.starts[j // 2] + j % 2
                    if i >= len(anchors)
                    else (j % 2) * (2**depth),
                )
            )
    details = (
        _neighbours(live, copy, seg, expected[len(anchors) :], observed[len(anchors) :])
        if neighbours
        else {}
    )
    different = bool(rows) or bool(details and details["stability"]["mismatches"])
    return dict(
        **details,
        schema="erasemap.live-neighbours.v1" if neighbours else "erasemap.live-labels.v1",
        depth=depth,
        pairs=n,
        live=live.version,
        copy=copy.version,
        live_calls=live.calls,
        copy_calls=copy.calls,
        live_inputs=live.inputs,
        copy_inputs=copy.inputs,
        raw=sum(not r["synthetic"] for r in rows),
        refined=sum(bool(r["synthetic"]) for r in rows),
        differences=rows,
        status="DIFFERENT" if different else "NO_DIFFERENCE_OBSERVED",
    )


def _neighbours(
    live: Reader, copy: Reader, seg: Brackets, clean: tuple[Label, ...], old: tuple[Label, ...]
) -> dict[str, Any]:
    """Stay inside each authorized segment. Never silently duplicate a coordinate."""
    near = []
    for j, x in enumerate(seg.points):
        opposite = seg.points[j ^ 1]
        for fraction in (1 / 8, 1 / 4):
            near.append(tuple(v + (u - v) * fraction for v, u in zip(x, opposite, strict=True)))
    if len(set((*near, *seg.points))) != 3 * len(clean):
        raise StoreError("Примеры совпали. Уменьшите число делений или выберите другие пары.")
    inputs = tuple(near)
    sides = []
    for reader, original in ((live, clean), (copy, old)):
        responses = checked(reader, inputs)
        if (
            type(responses[0]) is not type(original[0])
            or checked(reader, inputs[::-1])[::-1] != responses
            or checked(reader, seg.points) != original
        ):
            raise StoreError("При повторной проверке поменялись ответы или тип класса.")
        sides.append([(v, *responses[2 * i : 2 * i + 2]) for i, v in enumerate(original)])
    groups: list[dict[str, Any]] = []
    for j, (left, right) in enumerate(zip(*sides, strict=True)):
        changed = sum(a != b for a, b in zip(left, right, strict=True))
        groups.append(
            dict(
                pair=j // 2 + 1,
                side=j % 2,
                live=list(left),
                copy=list(right),
                changed=changed,
                lower=max(changed - 2, 0),
            )
        )
    total = sum(int(g["changed"]) for g in groups)
    return dict(
        stability=dict(
            groups=groups,
            distinct=3 * len(clean),
            mismatches=total,
            lower=max(0, total - 2),
            all_three=sum(g["changed"] == 3 for g in groups),
            center_only=sum(g["changed"] == 1 and clean[j] != old[j] for j, g in enumerate(groups)),
        )
    )
