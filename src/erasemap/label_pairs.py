"""Compare deterministic class labels along numeric segments on authorised copies."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from math import isfinite
from typing import TypeAlias

from erasemap.neural_state import Vector

Label: TypeAlias = str | int
Inputs: TypeAlias = tuple[Vector, ...]
Predict: TypeAlias = Callable[[Inputs], Sequence[Label]]


def valid_label(value: object) -> bool:
    return (
        isinstance(value, str)
        and 0 < len(value) <= 100
        and bool(value.strip())
        and not any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF for c in value)
    ) or (type(value) is int and abs(value) < 2**53)


def checked(predict: Predict, data: Inputs) -> tuple[Label, ...]:
    labels = tuple(predict(data))
    if len(labels) != len(data) or not all(map(valid_label, labels)):
        raise ValueError("Expected one categorical label per input")
    if len({type(v) for v in labels}) != 1:
        raise ValueError("Inconsistent label types")
    return labels


@dataclass(frozen=True)
class Brackets:
    points: Inputs
    labels: tuple[Label, ...]
    # Exact dyadic fractions, relative to the original pair.
    starts: tuple[int, ...]
    depth: int = 0

    def __post_init__(self) -> None:
        if (
            not self.points
            or len(self.points) != len(self.labels)
            or len(self.points) != 2 * len(self.starts)
        ):
            raise ValueError("Wrong pair count")
        size = len(self.points[0])
        if size == 0 or any(len(x) != size or not all(map(isfinite, x)) for x in self.points):
            raise ValueError("Invalid feature dimensions")
        if any(a == b for a, b in zip(self.labels[::2], self.labels[1::2], strict=True)):
            raise ValueError("Expected different classes at both ends")

    def refine(self, predict: Predict) -> Brackets:
        """Every child keeps two distinct endpoint labels, even with a third class."""
        mids = tuple(
            tuple((x + y) * 0.5 for x, y in zip(a, b, strict=True))
            for a, b in zip(self.points[::2], self.points[1::2], strict=True)
        )
        if any(x in self.points[2 * i : 2 * i + 2] for i, x in enumerate(mids)):
            raise ValueError("Cannot bisect at this precision")
        labels = checked(predict, mids)
        result, classes, starts = list(self.points), list(self.labels), []
        for i, y in enumerate(labels):
            if type(y) is not type(self.labels[2 * i]):
                raise ValueError("Labels changed type")
            right = int(y == self.labels[2 * i])
            j = 2 * i + (1 - right)
            result[j], classes[j] = mids[i], y
            starts.append(self.starts[i] * 2 + right)
        return Brackets(tuple(result), tuple(classes), tuple(starts), self.depth + 1)
