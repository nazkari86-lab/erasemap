"""Compare live and restored Qdrant collections and model deployments."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from hashlib import sha256
from http.client import HTTPException
from math import isfinite
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from erasemap.live_stores import StoreError, _load_unique, valid_subject
from erasemap.qdrant_content import ContentSelection, PointDigest

_STAGES = ("live", "restored")
_MAX_BYTES = 1024 * 1024
_QDRANT_PAGE_SIZE = 250
_QDRANT_READ_LIMIT = 2_000
_QDRANT_PREVIEW = 20


class _LargeResponse(StoreError):
    pass


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


_OPENER = build_opener(ProxyHandler({}), _NoRedirect())


def _endpoint(url: Any, *, base: bool) -> str:
    if not isinstance(url, str) or not url.isascii() or any(c.isspace() for c in url):
        raise ValueError("Expect an ASCII service URL without credentials.")
    parts = urlsplit(url)
    if (
        parts.scheme not in {"http", "https"}
        or not parts.hostname
        or parts.username is not None
        or parts.query
        or parts.fragment
        or "\\" in url
        or (parts.scheme == "http" and parts.hostname not in {"localhost", "127.0.0.1", "::1"})
        or (base and parts.path not in {"", "/"})
    ):
        raise ValueError("Use HTTPS or a local HTTP URL, without credentials, query or fragment.")
    # Accessing port also validates invalid or out-of-range port numbers.
    if parts.port == 0:
        raise ValueError("Use a nonzero service port.")
    return url.rstrip("/") if base else url


def _secret(row: dict[str, Any]) -> str:
    name = row.get("key_env")
    if name is None:
        return ""
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
        raise ValueError("key_env must name an environment variable.")
    key = os.environ.get(name)
    if not key or not re.fullmatch(r"[!-~]+", key):
        raise ValueError(f"Set the service key in {name}.")
    return key


def _read_json(path: Path) -> Any:
    with path.open("rb") as stream:
        data = stream.read(_MAX_BYTES + 1)
    if len(data) > _MAX_BYTES:
        raise ValueError("Audit configuration and probe files must be under 1 MiB.")
    return json.loads(data, object_pairs_hook=_load_unique, parse_constant=_bad_constant)


def _bad_constant(value: str) -> None:
    raise ValueError("JSON must contain finite numbers.")


def _service_json(
    url: str,
    header: str,
    key: str,
    payload: dict[str, Any] | None = None,
    *,
    timeout: int = 8,
) -> dict[str, Any]:
    data = None if payload is None else json.dumps(payload, allow_nan=False).encode("utf-8")
    return _service_request(url, key, header, data, {"Content-Type": "application/json"}, timeout)


def _service_request(
    url: str,
    key: str,
    header: str,
    data: bytes | Iterable[bytes] | None,
    headers: dict[str, str],
    timeout: int,
) -> dict[str, Any]:
    headers = {**headers, "Accept": "application/json"}
    if key:
        headers[header] = f"Bearer {key}" if header == "Authorization" else key
    try:
        with _OPENER.open(Request(url, data=data, headers=headers), timeout=timeout) as response:
            if response.status not in (200, 201) or "Content-Range" in response.headers:
                raise ValueError
            lengths = response.headers.get_all("Content-Length", [])
            if lengths and (
                len(lengths) != 1 or "Transfer-Encoding" in response.headers
                or not re.fullmatch(r"[0-9]+", lengths[0])
            ):
                raise ValueError
            raw = response.read(_MAX_BYTES + 1)
            if lengths and len(raw) != int(lengths[0]) and len(raw) <= _MAX_BYTES:
                raise ValueError
        if len(raw) > _MAX_BYTES:
            raise _LargeResponse("Сервис вернул слишком большой ответ.")
        result = json.loads(raw, object_pairs_hook=_load_unique, parse_constant=_bad_constant)
        if not isinstance(result, dict):
            raise ValueError
        return result
    except _LargeResponse:
        raise
    except HTTPError as error:
        error.close()
        raise StoreError(f"Сервис вернул HTTP {error.code}. Проверьте адрес и доступ.") from None
    except (ValueError, RecursionError):
        raise StoreError("Сервис вернул некорректный или слишком большой ответ.") from None
    except (OSError, URLError, HTTPException):
        raise StoreError("Сервис недоступен или не ответил вовремя.") from None


@dataclass(frozen=True)
class QdrantTarget:
    base: str
    collection: str
    key: str

    def query(self, operation: str = "", **payload: Any) -> dict[str, Any]:
        path = f"/collections/{quote(self.collection, safe='')}{operation}"
        data = _service_json(self.base + path, "api-key", self.key, payload or None)
        result = data.get("result")
        if data.get("status") != "ok" or not isinstance(result, dict):
            raise StoreError("Qdrant не подтвердил выполнение запроса.")
        return result


@dataclass(frozen=True)
class ModelTarget:
    endpoint: str
    key: str


def recovery_assessment(
    report: dict[str, object], live: dict[str, Any], restored: dict[str, Any]
) -> dict[str, str]:
    content = report.get("content_comparison")
    changed = isinstance(content, dict) and bool(content["changed_count"])
    if report.get("live_stable") is False:
        reason = "working_unverified" if live["status"] == "UNVERIFIED" else "working_changed"
    elif report.get("comparison_issue") == "control_failed":
        reason = "control_failed"
    elif report.get("comparison_issue") == "same_model_version":
        reason = "same_model_version"
    elif live["status"] == "UNVERIFIED":
        reason = "working_unverified"
    elif restored["status"] == "UNVERIFIED":
        reason = "copy_unverified"
    elif report.get("live_stable") is None and "live_stable" in report:
        reason = "working_inventory_partial"
    elif report.get("comparison_issue") == "live_inventory_truncated":
        reason = "working_inventory_partial"
    elif report.get("comparison_complete") is False:
        reason = "copy_inventory_partial"
    elif isinstance(content, dict) and not content["complete"]:
        reason = "content_fields_missing"
    elif report["returned"]:
        return {"status": "RETURN_DETECTED"}
    else:
        return {"status": "CONTENT_CHANGED" if changed else "RETURN_NOT_DETECTED"}
    return {
        "status": "PARTIAL_RETURN_DETECTED" if report["returned"] else (
            "PARTIAL_CONTENT_CHANGED" if changed else "UNVERIFIED"
        ),
        "reason": reason,
    }


@dataclass(frozen=True)
class ExternalAudit:
    qdrant: dict[str, QdrantTarget]
    payload_field: str
    subject_type: str
    model: dict[str, ModelTarget]
    probe_file: Path | None
    panel_probes: dict[str, list[dict[str, Any]]] | None = None
    content: ContentSelection | None = None

    def options(self) -> dict[str, object]:
        return {
            "qdrant": [target.collection for target in self.qdrant.values()],
            "payload_field": self.payload_field,
            "subject_type": self.subject_type,
            "model": bool(self.model),
            "vectors": self.content.vectors if self.content else False,
            "fields": list(self.content.fields) if self.content else [],
        }

    def for_model_run(self, subject: str) -> ExternalAudit:
        """Read a configured probe file once, before contacting either model."""
        valid_subject(subject)
        if self.panel_probes is not None or self.probe_file is None:
            return self
        rows = _load_probes(self.probe_file, subject)
        return replace(self, panel_probes={subject: rows})

    def compare(
        self,
        subject: str,
        kind: str,
        *,
        expected_version: str = "",
        expected_live: str = "",
    ) -> dict[str, object]:
        run = self.for_model_run(subject) if kind == "model" else self
        live = run.observe(subject, kind, "live", expected_live)
        restored = run.observe(subject, kind, "restored", expected_version)
        return self._report(subject, kind, live, restored, self.content)

    def observe(
        self,
        subject: str,
        kind: str,
        stage: str,
        expected_version: str = "",
    ) -> dict[str, Any]:
        valid_subject(subject)
        qdrant_value: str | int = subject
        if kind == "qdrant" and self.subject_type == "integer":
            if not re.fullmatch(r"0|[1-9][0-9]{0,18}", subject) or int(subject) > 2**63 - 1:
                raise StoreError(
                    "Для этого Qdrant укажите целое число от 0 до 9223372036854775807."
                )
            qdrant_value = int(subject)
        if kind == "model":
            if self.panel_probes is None:
                probes = _load_probes(self.probe_file, subject)
            elif subject in self.panel_probes:
                probes = self.panel_probes[subject]
            else:
                raise StoreError("Сохраните тесты модели для выбранного ID.")
        try:
            if kind == "qdrant" and stage in self.qdrant:
                result = self._qdrant_stage(self.qdrant[stage], qdrant_value)
            elif kind == "model" and stage in self.model:
                result = _model_stage(self.model[stage], probes)
                if expected_version and result["version"] != expected_version:
                    result.update(status="UNVERIFIED", reason="API отвечает другой версией модели.")
            else:
                result = {"status": "UNVERIFIED", "reason": "Подключение ещё не настроено."}
        except StoreError as error:
            result = {"status": "UNVERIFIED", "reason": str(error)}
        result["observed_at"] = datetime.now(UTC).isoformat()
        return result

    @staticmethod
    def _report(
        subject: str, kind: str, live: dict[str, Any], restored: dict[str, Any],
        content: ContentSelection | None = None,
    ) -> dict[str, object]:
        report: dict[str, object] = {
            "subject": subject,
            "kind": kind,
            "live": live,
            "restored": restored,
            "returned": live["status"] == "NOT_DETECTED" and restored["status"] == "PRESENT",
        }
        if kind == "model" and any(
            stage.get("controls_passed") != stage.get("controls_total")
            for stage in (live, restored)
        ):
            report["returned"] = False
            report["comparison_issue"] = "control_failed"
        elif kind == "model" and all(stage["status"] != "UNVERIFIED" for stage in (live, restored)):
            if live["version"].strip() == restored["version"].strip():
                report["returned"] = False
                report["comparison_issue"] = "same_model_version"
                report["assessment"] = recovery_assessment(report, live, restored)
                return report
            pairs = [
                (left, right)
                for left, right in zip(live["probes"], restored["probes"], strict=True)
                if left["role"] == "subject"
            ]
            changed = [
                a["name"] for a, b in pairs if a["prediction"] != b["prediction"]
            ]
            report["model_output_changes"] = {
                "checked_count": len(pairs),
                "changed_count": len(changed),
                "changed_tests": changed,
                "same_match_changed_value": [
                    a["name"] for a, b in pairs
                    if a["prediction"] != b["prediction"] and a["matched"] == b["matched"]
                ],
            }
            live_matches, restored_matches = (
                [
                    row["name"]
                    for row in stage["probes"]
                    if row["role"] == "subject" and row["matched"]
                ]
                for stage in (live, restored)
            )
            live_names, restored_names = set(live_matches), set(restored_matches)
            return_tests = [name for name in restored_matches if name not in live_names]
            report["model_test_changes"] = {
                "in_both": [name for name in live_matches if name in restored_names],
                "restored_only": return_tests,
                "live_only": [name for name in live_matches if name not in restored_names],
            }
            report["returned"] = bool(return_tests)
        if (
            kind == "qdrant"
            and live["status"] != "UNVERIFIED"
            and restored["status"] != "UNVERIFIED"
        ):
            live_ids = live.get("_point_ids", live.get("ids", []))
            restored_ids = restored.get("_point_ids", restored.get("ids", []))
            live_complete = len(live_ids) == live["count"]
            restored_complete = len(restored_ids) == restored["count"]
            report["comparison_complete"] = live_complete and restored_complete
            if live_complete:
                seen = set(live_ids)
                reappeared = [point for point in restored_ids if point not in seen]
                report["reappeared_sample_ids"] = reappeared[:_QDRANT_PREVIEW]
                report["returned_count"] = len(reappeared)
                report["returned"] = bool(reappeared)
                report["shared_count"] = len(restored_ids) - len(reappeared)
                if restored_complete:
                    in_copy = set(restored_ids)
                    live_only = [point for point in live_ids if point not in in_copy]
                    report["live_only_count"] = len(live_only)
                    report["live_only_sample_ids"] = live_only[:_QDRANT_PREVIEW]
            else:
                report["comparison_issue"] = "live_inventory_truncated"
            # Shared points remain comparable even when absence from either list is uncertain.
            if content is not None:
                report["content_comparison"] = content.compare(
                    live["_point_content"], restored["_point_content"],
                    complete=live_complete and restored_complete, preview=_QDRANT_PREVIEW,
                )
        if kind == "qdrant":
            for stage in (live, restored):
                stage.pop("_point_ids", None)
                stage.pop("_point_content", None)
            if content is not None:
                report["content_requested"] = {
                    "vectors": content.vectors, "fields": list(content.fields)
                }
        report["assessment"] = recovery_assessment(report, live, restored)
        return report

    def check_qdrant_schema(self, target: QdrantTarget) -> None:
        schema = target.query().get("payload_schema")
        field = schema.get(self.payload_field) if isinstance(schema, dict) else None
        if not isinstance(field, dict) or field.get("data_type") != self.subject_type:
            raise StoreError("Проверьте имя и тип индекса поля ID в настройках коллекции Qdrant.")

    def _qdrant_stage(self, target: QdrantTarget, value: str | int) -> dict[str, Any]:
        filter_value = {"must": [{"key": self.payload_field, "match": {"value": value}}]}
        self.check_qdrant_schema(target)
        found = target.query("/points/count?timeout=5", exact=True, filter=filter_value).get(
            "count"
        )
        if type(found) is not int or found < 0:
            raise StoreError("Число точек и выборка расходятся. Повторите проверку.")
        fingerprints: dict[str, PointDigest] = {}
        ids = _qdrant_point_ids(target, filter_value, found, self.content, fingerprints)
        return {
            "status": "PRESENT" if found else "NOT_DETECTED",
            "count": found,
            "ids": ids[:_QDRANT_PREVIEW],
            "ids_checked": len(ids),
            "ids_complete": len(ids) == found,
            "ids_sha256": sha256(json.dumps(ids, separators=(",", ":")).encode()).hexdigest(),
            "_point_ids": ids,
            "_point_content": fingerprints,
            "collection": target.collection,
            "payload_field": self.payload_field,
            "subject_type": self.subject_type,
        }


def _owner_matches(payload, key: str, expected: str | int) -> bool:
    """Resolve a simple payload path or an array path, without coercing IDs."""
    values = [payload]
    for component in key.split("."):
        part = re.fullmatch(r"([A-Za-z0-9_-]+)(?:\[([0-9]*)\])?", component)
        if not part:
            return False
        name, index = part.groups()
        values = [o[name] for o in values if isinstance(o, dict) and name in o]
        if index is not None:
            values = [
                v for items in values if isinstance(items, list)
                for i, v in enumerate(items) if not index or i == int(index)
            ]
    return any(
        type(item) is type(expected) and item == expected
        for value in values for item in (value if isinstance(value, list) else [value])
    )


def _valid_point_id(value: Any) -> bool:
    return (type(value) is int and 0 <= value < 2**64) or (
        isinstance(value, str) and bool(value.strip())
    )


def _qdrant_point_ids(
    target: QdrantTarget,
    filter_value: dict[str, Any],
    count: int,
    content: ContentSelection | None = None,
    fingerprints: dict[str, PointDigest] | None = None,
) -> list[str]:
    owner = filter_value["must"][0] if filter_value else None
    fields = list(content.fields) if content else []
    if owner and owner["key"] not in fields:
        fields.append(owner["key"])
    query: dict[str, Any] = {
        "filter": filter_value,
        "with_payload": fields or False,
        "with_vector": bool(content and content.vectors),
    }
    page_limit = min(_QDRANT_PAGE_SIZE, 16) if content else _QDRANT_PAGE_SIZE
    ids: list[str] = []
    seen: set[str] = set()
    offsets: set[str | int] = set()
    limit = min(_QDRANT_READ_LIMIT, count)
    while True:
        page_size = max(1, min(page_limit, limit - len(ids)))
        try:
            data = target.query(
                "/points/scroll?timeout=5&consistency=all", limit=page_size, **query
            )
        except _LargeResponse:
            if not content or page_size <= 1:
                raise
            page_limit = (page_size + 1) // 2
            continue
        points, offset = data.get("points"), data.get("next_page_offset")
        if not isinstance(points, list) or len(points) != min(page_size, limit - len(ids)):
            break
        if any(
            not isinstance(point, dict) or not _valid_point_id(point.get("id"))
            for point in points
        ):
            break
        # Scroll offsets identify the first point of the next page, inclusively.
        if "offset" in query and points[0]["id"] != query["offset"]:
            break
        if owner and any(
            not _owner_matches(point.get("payload"), owner["key"], owner["match"]["value"])
            for point in points
        ):
            raise StoreError("Qdrant не подтвердил владельца каждой точки.")
        new_ids = [str(point["id"]) for point in points]
        if len(set(new_ids)) != len(new_ids) or seen.intersection(new_ids):
            break
        if content is not None:
            assert fingerprints is not None
            for key, point in zip(new_ids, points, strict=True):
                fingerprints[key] = content.fingerprint(point)
        ids.extend(new_ids)
        seen.update(new_ids)
        if (offset is None) != (len(ids) == count):
            break
        if offset is not None and (not _valid_point_id(offset) or offset in offsets):
            break
        if len(ids) == limit:
            return ids
        offsets.add(offset)
        query["offset"] = offset
    raise StoreError("Число точек и страницы Qdrant расходятся. Повторите проверку.")


def _number(value: Any) -> bool:
    return type(value) in {int, float} and abs(value) <= 1e100 and isfinite(value)


def validate_control_inputs(rows: list[dict[str, Any]]) -> None:
    checked = [row["input"] for row in rows if row["role"] == "subject"]
    if any(row["input"] in checked for row in rows if row["role"] == "control"):
        raise StoreError("Для контроля нужен другой вход, отличный от проверяемых примеров.")


def _load_probes(path: Path | None, subject: str) -> list[dict[str, Any]]:
    if path is None:
        raise StoreError("Сохраните тесты модели для выбранного ID.")
    try:
        subjects = _read_json(path)
        if not isinstance(subjects, dict):
            raise ValueError
    except (OSError, ValueError, RecursionError):
        raise StoreError("Файл тестов модели недоступен или содержит неправильные тесты.") from None
    rows = subjects.get(subject)
    if rows is None:
        raise StoreError("Файл тестов модели не содержит примеров для этого ID.")
    _validate_probes(rows)
    return rows


def _validate_probes(rows: Any) -> None:
    try:
        if not isinstance(rows, list) or not 2 <= len(rows) <= 20:
            raise ValueError
        names = set()
        roles = set()
        for row in rows:
            if (
                not isinstance(row, dict)
                or set(row) != {"name", "role", "input", "rule", "value"}
                or not isinstance(row["name"], str)
                or not 1 <= len(row["name"]) <= 80
                or row["name"] in names
                or row["role"] not in ("subject", "control")
                or row["rule"] not in ("equals", "contains", "at_least", "at_most")
            ):
                raise ValueError
            names.add(row["name"])
            roles.add(row["role"])
            value = row["value"]
            if row["rule"] in ("at_least", "at_most"):
                if not _number(value):
                    raise ValueError
            elif not isinstance(value, str) or not 1 <= len(value) <= 500:
                raise ValueError
        if roles != {"subject", "control"}:
            raise ValueError
        json.dumps(rows, allow_nan=False)
    except (TypeError, ValueError, RecursionError):
        raise StoreError("Проверьте набор тестов модели и контрольные примеры.") from None
    validate_control_inputs(rows)


def _scalar(text: str) -> int | float:
    raw = text.strip().replace(",", ".")
    value = int(raw) if re.fullmatch(r"[+-]?[0-9]+", raw) else float(raw)
    if not _number(value):
        raise ValueError
    return value


def panel_model_probe(
    name: str, role: str, rule: str, value: str, text: str, kind: str
) -> dict[str, Any]:
    if rule not in {"equals", "contains", "at_least", "at_most"} or not text or len(text) > 8192:
        raise ValueError
    if rule in {"at_least", "at_most"}:
        threshold: str | int | float = _scalar(value)
    else:
        threshold = value
        if not 1 <= len(value) <= 500:
            raise ValueError
    if kind == "text":
        model_input: str | int | float | list[float] = text
    elif kind == "scalar":
        model_input = _scalar(text)
    elif kind == "numbers":
        model_input = [float(item.strip()) for item in text.split(",")]
        if not all(_number(item) for item in model_input):
            raise ValueError
    else:
        raise ValueError
    return {"name": name, "role": role, "rule": rule, "value": threshold, "input": model_input}


def _matched(prediction: Any, probe: dict[str, Any]) -> bool:
    expected = probe["value"]
    if probe["rule"] in ("equals", "contains") and isinstance(prediction, str):
        return prediction == expected if probe["rule"] == "equals" else expected in prediction
    if probe["rule"] in ("at_least", "at_most") and _number(prediction):
        return bool(
            prediction >= expected if probe["rule"] == "at_least" else prediction <= expected
        )
    raise StoreError("Тип ответа модели не подходит к условию теста.")


def _model_stage(target: ModelTarget, probes: list[dict[str, Any]]) -> dict[str, Any]:
    _validate_probes(probes)
    result = _service_json(
        target.endpoint,
        "Authorization",
        target.key,
        {"inputs": [probe["input"] for probe in probes]},
    )
    predictions = result.get("predictions")
    version = result.get("model_version")
    if (
        not isinstance(version, str)
        or not 1 <= len(version.strip()) <= 120
        or not isinstance(predictions, list)
        or len(predictions) != len(probes)
        or not all(
            _number(value) or (isinstance(value, str) and len(value) <= 1000)
            for value in predictions
        )
    ):
        raise StoreError("API модели должно вернуть версию и по одному ответу на каждый тест.")
    rows = [
        {
            "name": probe["name"],
            "role": probe["role"],
            "rule": probe["rule"],
            "value": probe["value"],
            "prediction": prediction,
            "matched": _matched(prediction, probe),
        }
        for probe, prediction in zip(probes, predictions, strict=True)
    ]
    hits = sum(row["matched"] for row in rows if row["role"] == "subject")
    controls = [row for row in rows if row["role"] == "control"]
    return {
        "status": "PRESENT"
        if hits
        else "NOT_DETECTED"
        if all(row["matched"] for row in controls)
        else "UNVERIFIED",
        "version": version,
        "hits": hits,
        "probes": rows,
        "controls_passed": sum(row["matched"] for row in controls),
        "controls_total": len(controls),
    }


def _stage_rows(group: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    rows = []
    for name in _STAGES:
        row = group.get(name)
        if not isinstance(row, dict):
            raise ValueError("Configure both live and restored targets.")
        rows.append((name, row))
    return rows


def load_external_audit(path: Path) -> ExternalAudit:
    data = _read_json(path)
    if not isinstance(data, dict) or not data or set(data) - {"qdrant", "model"}:
        raise ValueError("Audit configuration must contain qdrant, model or both.")
    qdrant = {}
    model = {}
    payload_field = ""
    subject_type = ""
    probe_file = None
    if "qdrant" in data:
        group = data["qdrant"]
        if not isinstance(group, dict) or set(group) != {"payload_field", "subject_type", *_STAGES}:
            raise ValueError("Qdrant requires payload_field, subject_type, live and restored.")
        payload_field = group["payload_field"]
        subject_type = group["subject_type"]
        if (
            not isinstance(payload_field, str)
            or not re.fullmatch(r"[A-Za-z0-9_.\[\]-]{1,128}", payload_field)
            or subject_type not in ("keyword", "integer")
        ):
            raise ValueError("Set the Qdrant payload field and its type (keyword or integer).")
        for name, row in _stage_rows(group):
            if not {"url", "collection"} <= row.keys() or set(row) - {
                "url",
                "collection",
                "key_env",
            }:
                raise ValueError("Qdrant target requires url, collection and optional key_env.")
            collection = row["collection"]
            if not isinstance(collection, str) or not re.fullmatch(
                r"[A-Za-z0-9_-]{1,128}", collection
            ):
                raise ValueError("Use a plain Qdrant collection name.")
            qdrant[name] = QdrantTarget(_endpoint(row["url"], base=True), collection, _secret(row))
        if qdrant["live"].collection == qdrant["restored"].collection and (
            qdrant["live"].base == qdrant["restored"].base
        ):
            raise ValueError("Use a separate restored Qdrant collection or server.")
    if "model" in data:
        group = data["model"]
        if not isinstance(group, dict) or set(group) != {"probes", *_STAGES}:
            raise ValueError("Model requires probes, live and restored.")
        if not isinstance(group["probes"], str) or not group["probes"]:
            raise ValueError("Set a path to the model probe JSON.")
        probe_file = path.parent / group["probes"]
        for name, row in _stage_rows(group):
            if "url" not in row or set(row) - {"url", "key_env"}:
                raise ValueError("Model target requires url and optional key_env.")
            model[name] = ModelTarget(_endpoint(row["url"], base=False), _secret(row))
        if model["live"].endpoint == model["restored"].endpoint:
            raise ValueError("Use distinct endpoints for the current and restored model.")
    return ExternalAudit(qdrant, payload_field, subject_type, model, probe_file)
