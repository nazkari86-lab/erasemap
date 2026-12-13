"""Compare explicitly requested Qdrant data without exporting values or fingerprints."""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from hashlib import sha256
from typing import Any

from erasemap.live_stores import StoreError

_CONTENT_ERROR = "Qdrant не вернул корректное содержимое выбранных полей или векторов."


@dataclass(frozen=True)
class PointDigest:
    vector: bytes | None
    fields: dict[str, bytes | None]


def _digest(value: Any) -> bytes:
    # Exact JSON representation after decoding. Order of object keys is irrelevant.
    try:
        data = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (ValueError, TypeError, RecursionError):
        raise StoreError(_CONTENT_ERROR) from None
    return sha256(data.encode()).digest()


def _dense(value: Any) -> bool:
    return (
        isinstance(value, list)
        and bool(value)
        and all(type(x) in (int, float) and abs(x) <= 1e100 and math.isfinite(x) for x in value)
    )


def _valid_vector(value: Any) -> bool:
    if _dense(value):
        return True
    if isinstance(value, list) and value:
        return all(_dense(row) and len(row) == len(value[0]) for row in value)
    if not isinstance(value, dict) or set(value) != {"indices", "values"}:
        return False
    indices, values = value["indices"], value["values"]
    return (
        isinstance(indices, list)
        and (values == [] or _dense(values))
        and len(indices) == len(values)
        and all(type(i) is int and 0 <= i < 2**32 for i in indices)
        and len(set(indices)) == len(indices)
    )


@dataclass(frozen=True)
class ContentSelection:
    vectors: bool
    fields: tuple[str, ...]

    def __post_init__(self) -> None:
        if (
            type(self.vectors) is not bool
            or not (self.vectors or self.fields)
            or len(self.fields) > 12
            or len(set(self.fields)) != len(self.fields)
            or any(not re.fullmatch(r"[\w-]{1,64}", field) for field in self.fields)
        ):
            raise StoreError(
                "Выберите векторы или до 12 разных полей через запятую. "
                "Для имени допустимы буквы, цифры, дефис и подчёркивание."
            )

    def fingerprint(self, point: dict[str, Any]) -> PointDigest:
        vector_hash = None
        if self.vectors:
            vector = point.get("vector")
            if isinstance(vector, dict):
                valid = bool(vector) and all(_valid_vector(v) for v in vector.values())
            else:
                valid = _valid_vector(vector)
            if not valid:
                raise StoreError(_CONTENT_ERROR)
            vector_hash = _digest(vector)
        fields: dict[str, bytes | None] = {}
        if self.fields:
            payload = point.get("payload")
            if not isinstance(payload, dict):
                raise StoreError(_CONTENT_ERROR)
            for field in self.fields:
                # An absent key and a key containing JSON null are different.
                fields[field] = _digest(payload[field]) if field in payload else None
        return PointDigest(vector_hash, fields)

    def compare(
        self,
        live: dict[str, PointDigest],
        restored: dict[str, PointDigest],
        *,
        complete: bool,
        preview: int,
    ) -> dict[str, Any]:
        shared = [key for key in restored if key in live]
        changed = 0
        vectors = 0
        counts = dict.fromkeys(self.fields, 0)
        observed: set[str] = set()
        samples: list[dict[str, Any]] = []
        for key in shared:
            a, b = live[key], restored[key]
            vector_differs = a.vector != b.vector
            vectors += vector_differs
            differences = []
            for field in self.fields:
                left, right = a.fields[field], b.fields[field]
                if left is not None or right is not None:
                    observed.add(field)
                if left != right:
                    counts[field] += 1
                    differences.append(field)
            if vector_differs or differences:
                changed += 1
                if len(samples) < preview:
                    samples.append({"id": key, "vector": vector_differs, "fields": differences})
        missing = sorted(set(self.fields) - observed) if shared else []
        return {
            "complete": complete and not missing,
            "checked_count": len(shared),
            "changed_count": changed,
            "vector_changed_count": vectors if self.vectors else None,
            "fields": counts,
            "unobserved_fields": missing,
            "sample_ids": [row["id"] for row in samples],
            "samples": samples,
        }
