"""Session-scoped external connections and isolated recovery for the live panel."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from dataclasses import replace
from hashlib import sha256
from secrets import token_hex
from threading import Lock
from typing import Any, BinaryIO
from urllib.parse import urlsplit

from erasemap import model_seal, step_record
from erasemap.live_external_audit import (
    ExternalAudit,
    ModelTarget,
    QdrantTarget,
    _endpoint,
    _service_json,
    _service_request,
    panel_model_probe,
    recovery_assessment,
    validate_control_inputs,
)
from erasemap.live_gap import compare_paths
from erasemap.live_label_audit import compare_labels
from erasemap.live_stores import StoreError, _load_unique, valid_subject
from erasemap.qdrant_content import ContentSelection

QDRANT_FIELDS = ("url", "key", "collection", "field", "subject_type", "restored")
MODEL_FIELDS = ("live_url", "live_key", "copy_url", "copy_key", "restore_url", "restore_key")
PROBE_FIELDS = (
    "subject",
    "input_type",
    "target",
    "target_rule",
    "target_value",
    "control",
    "control_rule",
    "control_value",
)


def _key(value: str) -> str:
    if value and not re.fullmatch(r"[!-~]{1,1024}", value):
        raise ValueError
    return value


def _collection(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value):
        raise ValueError
    return value


class AuditPanel:
    def __init__(self, audit: ExternalAudit | None) -> None:
        self.audit = audit or ExternalAudit({}, "", "", {}, None)
        self.lock = Lock()
        self.pending: step_record.Pending | None = None
        self.revision = token_hex(16)
        self.restore_target: ModelTarget | None = None
        self.restored_version = ""

    def options(self) -> dict[str, object]:
        return {
            **self.audit.options(),
            "revision": self.revision,
            "restore_model": self.restore_target is not None,
            "compare_qdrant": "restored" in self.audit.qdrant,
            "compare_model": "restored" in self.audit.model,
            "panel_probes": self.audit.panel_probes is not None,
        }

    def connect_qdrant(self, args: dict[str, str]) -> dict[str, object]:
        try:
            url = _endpoint(args["url"], base=True)
            live = QdrantTarget(url, _collection(args["collection"]), _key(args["key"]))
            field, kind = args["field"], args["subject_type"]
            if not re.fullmatch(r"[A-Za-z0-9_.\[\]-]{1,128}", field) or kind not in (
                "keyword",
                "integer",
            ):
                raise ValueError
            targets = {"live": live}
            if args["restored"]:
                name = _collection(args["restored"])
                if name == live.collection:
                    raise ValueError
                targets["restored"] = replace(live, collection=name)
        except ValueError:
            raise StoreError(
                "Проверьте URL, ключ, имена коллекций и поле ID. Для удалённого URL нужен HTTPS."
            ) from None
        content = None
        if "vectors" in args:
            if args["vectors"] not in ("yes", "no"):
                raise StoreError("Выберите, нужно ли сравнивать векторы.")
            raw = args["fields"].strip()
            fields = tuple(name.strip() for name in raw.split(",")) if raw else ()
            content = ContentSelection(args["vectors"] == "yes", fields)
        candidate = replace(
            self.audit, qdrant=targets, payload_field=field, subject_type=kind, content=content
        )
        for target in targets.values():
            candidate.check_qdrant_schema(target)
        self.audit = candidate
        self.pending = None
        self.revision = token_hex(16)
        return self.options()

    def connect_model(self, args: dict[str, str]) -> dict[str, object]:
        try:
            live = ModelTarget(_endpoint(args["live_url"], base=False), _key(args["live_key"]))
            model = {"live": live}
            if args["copy_url"]:
                model["restored"] = ModelTarget(
                    _endpoint(args["copy_url"], base=False),
                    _key(args["copy_key"]),
                )
            restore = None
            if args["restore_url"]:
                restore = ModelTarget(
                    _endpoint(args["restore_url"], base=False), _key(args["restore_key"])
                )
            addresses = [target.endpoint for target in model.values()]
            if restore:
                addresses.append(restore.endpoint)
            if len(set(addresses)) != len(addresses) or len(addresses) == 1:
                raise ValueError
        except ValueError:
            raise StoreError(
                "Укажите разные адреса рабочей модели, копии или API восстановления."
            ) from None
        self.audit = replace(self.audit, model=model, panel_probes={})
        self.restore_target = restore
        self.restored_version = ""
        self.pending = None
        self.revision = token_hex(16)
        return self.options()

    def gap(self, args: dict[str, str]) -> dict[str, object]:
        self.pending = None
        return compare_paths(self.audit.model, self.restored_version, args, self.revision)

    def sealed_copy(self, args: dict[str, str]) -> dict[str, object]:
        return model_seal.inspect_copy(
            self.audit.model.get("restored"), self.restored_version, args, self.revision
        )

    def recorded_gap(self, args: dict[str, str]) -> dict[str, object]:
        self.pending = None
        fields = args.copy()
        pin = fields.pop("pin")
        try:
            step_record.parse_pin(pin)
            if fields["scope"] != "modes":
                raise ValueError
        except ValueError:
            raise StoreError("Укажите код запуска от сервиса обучения и два режима.") from None
        report = self.gap(fields)
        if step_record.needs_record(report):
            self.pending = step_record.Pending(self.revision, token_hex(24), pin, report)
        return {"before": report, "challenge": self.pending.challenge if self.pending else ""}

    def review_record(self, args: dict[str, str]) -> dict[str, object]:
        current = self.pending
        if not current or args["challenge"] != current.challenge:
            raise StoreError("Сравнение устарело. Проверьте варианты ещё раз.")
        self.pending = None
        try:
            return current.resolve(args, self.revision)
        except (ValueError, RecursionError):
            raise StoreError(
                "Запись не принята. Проверьте подпись, код запуска и версию копии. "
                "Сохраняется исходный вывод. Для повтора проверьте варианты ещё раз."
            ) from None

    def label_pairs(self, args: dict[str, str]) -> dict[str, object]:
        return compare_labels(self.audit.model, self.restored_version, args, self.revision)

    def neighbours(self, args: dict[str, str]) -> dict[str, object]:
        return compare_labels(
            self.audit.model, self.restored_version, args, self.revision, neighbours=True
        )

    def save_probes(self, args: dict[str, str]) -> dict[str, object]:
        subject = args["subject"]
        valid_subject(subject)
        try:
            rows = [
                panel_model_probe(
                    name,
                    role,
                    args[f"{prefix}_rule"],
                    args[f"{prefix}_value"],
                    args[prefix],
                    args["input_type"],
                )
                for prefix, name, role in (
                    ("target", "Проверяемая запись", "subject"),
                    ("control", "Контрольный пример", "control"),
                )
            ]
        except ValueError:
            raise StoreError("Проверьте входы модели и значения условий обоих тестов.") from None
        return self._save_probes(subject, rows)

    def save_probe_set(self, args: dict[str, str]) -> dict[str, object]:
        subject = args["subject"]
        valid_subject(subject)
        try:
            raw = json.loads(args["tests"], object_pairs_hook=_load_unique)
            if not isinstance(raw, list) or not 2 <= len(raw) <= 20:
                raise ValueError
            rows = []
            for item in raw:
                if (
                    not isinstance(item, dict)
                    or set(item) != {"name", "role", "input", "rule", "value"}
                    or not all(isinstance(value, str) for value in item.values())
                    or item["role"] not in {"subject", "control"}
                    or not 1 <= len(item["name"].strip()) <= 80
                ):
                    raise ValueError
                rows.append(
                    panel_model_probe(
                        item["name"].strip(),
                        item["role"],
                        item["rule"],
                        item["value"],
                        item["input"],
                        args["input_type"],
                    )
                )
            if len({row["name"] for row in rows}) != len(rows) or {row["role"] for row in rows} != {
                "subject",
                "control",
            }:
                raise ValueError
        except (ValueError, RecursionError):
            raise StoreError(
                "Задайте от 2 до 20 тестов. Нужны разные названия и примеры обоих типов."
            ) from None
        return self._save_probes(subject, rows)

    def _save_probes(self, subject: str, rows: list[dict[str, Any]]) -> dict[str, object]:
        validate_control_inputs(rows)
        probes = {**(self.audit.panel_probes or {})}
        if subject not in probes and len(probes) >= 32:
            raise StoreError("Лимит сессии — 32 набора тестов. Перезапустите панель.")
        probes[subject] = rows
        self.audit = replace(self.audit, panel_probes=probes)
        self.pending = None
        self.revision = token_hex(16)
        return {"saved": True, "revision": self.revision}

    def compare(self, subject: str, kind: str) -> dict[str, object]:
        version = self.restored_version if kind == "model" else ""
        return self.audit.compare(subject, kind, expected_version=version)

    def _verify_recovery(
        self, subject: str, kind: str, before: dict[str, Any], *, version: str = "",
        run: ExternalAudit | None = None,
    ) -> dict[str, object]:
        audit = run or self.audit
        live = audit.observe(subject, kind, "live")
        restored = audit.observe(subject, kind, "restored", version)
        fields = (
            ("status", "count", "ids_sha256", "_point_content")
            if kind == "qdrant"
            else ("status", "version", "probes")
        )
        sightings_match = live["status"] != "UNVERIFIED" and all(
            before.get(field) == live.get(field) for field in fields
        )
        stable = (
            None
            if kind == "qdrant" and sightings_match and not live.get("ids_complete")
            else sightings_match
        )
        report = audit._report(subject, kind, live, restored, audit.content)
        before.pop("_point_ids", None)
        before.pop("_point_content", None)
        report["live_before_restore"] = before
        report["live_stable"] = stable
        if not stable:
            report["returned"] = False
            for field in (
                "reappeared_sample_ids",
                "returned_count",
                "shared_count",
                "live_only_count",
                "live_only_sample_ids",
                "model_test_changes",
                "model_output_changes",
                "content_comparison",
            ):
                report.pop(field, None)
            if kind == "qdrant":
                report["comparison_complete"] = False
        report["assessment"] = recovery_assessment(report, live, restored)
        return report

    def restore_qdrant(self, subject: str, file: BinaryIO, length: int) -> dict[str, object]:
        if "live" not in self.audit.qdrant:
            raise StoreError("Сначала подключите рабочую коллекцию Qdrant.")
        working = self.audit.qdrant["live"]
        live = self.audit.observe(subject, "qdrant", "live")
        if live["status"] == "UNVERIFIED":
            raise StoreError(f"Рабочая коллекция не проверена. {live['reason']}")
        isolated = replace(working, collection=f"erasemap_restore_{token_hex(16)}")
        if isolated.query("/exists").get("exists") is not False:
            raise StoreError("Имя новой коллекции занято или недоступно для проверки.")
        digest = sha256()
        for part in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(part)
        file.seek(0)
        checksum = digest.hexdigest()
        boundary = f"erasemap_{token_hex(16)}"
        prefix = (
            f'--{boundary}\r\nContent-Disposition: form-data; name="snapshot"; '
            'filename="backup.snapshot"\r\nContent-Type: application/octet-stream\r\n\r\n'
        ).encode()
        suffix = f"\r\n--{boundary}--\r\n".encode()

        def chunks() -> Iterator[bytes]:
            yield prefix
            yield from iter(lambda: file.read(1024 * 1024), b"")
            yield suffix

        url = (
            f"{isolated.base}/collections/{isolated.collection}/snapshots/upload"
            f"?wait=true&priority=snapshot&checksum={checksum}"
        )
        try:
            result = _service_request(
                url,
                isolated.key,
                "api-key",
                chunks(),
                {
                    "Content-Type": f"multipart/form-data; boundary={boundary}",
                    "Content-Length": str(length + len(prefix) + len(suffix)),
                },
                150,
            )
            if result.get("status") != "ok" or result.get("result") is not True:
                raise StoreError("Qdrant не подтвердил восстановление.")
        except StoreError as error:
            raise StoreError(f"{error} Проверьте статус коллекции {isolated.collection}.") from None
        self.pending = None
        self.revision = token_hex(16)
        self.audit = replace(self.audit, qdrant={**self.audit.qdrant, "restored": isolated})
        return {
            **self._verify_recovery(subject, "qdrant", live),
            "recovery": {"collection": isolated.collection, "snapshot_sha256": checksum},
        }

    def restore_both(
        self, subject: str, checkpoint: str, revision: str, file: BinaryIO, length: int
    ) -> dict[str, object]:
        """One session lock, two isolated restores. Never retry an external write."""
        valid_subject(subject)
        if not revision or revision != self.revision:
            raise StoreError("Настройки изменились. Обновите страницу и проверьте подключения.")
        if "live" not in self.audit.qdrant or self.restore_target is None:
            raise StoreError("Подключите Qdrant и API восстановления модели.")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,119}", checkpoint):
            raise StoreError("Укажите ID сохранённой версии модели.")
        if self.audit.subject_type == "integer" and (
            not re.fullmatch(r"0|[1-9][0-9]{0,18}", subject) or int(subject) > 2**63 - 1
        ):
            raise StoreError("Укажите целочисленный ID владельца в Qdrant.")
        if subject not in (self.audit.panel_probes or {}):
            raise StoreError("Сохраните тесты модели для выбранного ID.")
        self.pending = None
        self.revision = token_hex(16)
        reports: dict[str, dict[str, object]] = {}
        errors: dict[str, str] = {}
        for kind in ("qdrant", "model"):
            try:
                reports[kind] = (
                    self.restore_qdrant(subject, file, length)
                    if kind == "qdrant"
                    else self.restore_model(subject, checkpoint)
                )
            except StoreError as error:
                errors[kind] = str(error)
            except Exception:
                # Do not discard a completed report or expose a raw remote exception.
                errors[kind] = "Проверка прервана. Перед повтором проверьте состояние сервиса."
        return {
            "subject": subject,
            "reports": reports,
            "errors": errors,
            "options": self.options(),
        }

    def restore_model(self, subject: str, checkpoint: str) -> dict[str, object]:
        target = self.restore_target
        if target is None:
            raise StoreError("Сначала укажите API восстановления модели.")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,119}", checkpoint):
            raise StoreError("Укажите ID сохранённой версии модели.")
        run = self.audit.for_model_run(subject)
        live = run.observe(subject, "model", "live")
        if (
            live["status"] == "UNVERIFIED"
            or live.get("controls_passed") != live.get("controls_total")
        ):
            raise StoreError("Рабочая модель не прошла проверку. Проверьте API и контрольный тест.")
        if live["version"].strip() == checkpoint:
            raise StoreError("Эта версия уже работает. Выберите другую сохранённую версию.")
        slot = f"erasemap-restore-{token_hex(16)}"
        response = _service_json(
            target.endpoint,
            "Authorization",
            target.key,
            {"checkpoint": checkpoint, "slot": slot},
            timeout=120,
        )
        try:
            endpoint = _endpoint(response.get("predict_url"), base=False)
            control_url, predict_url = urlsplit(target.endpoint), urlsplit(endpoint)
            if (
                (control_url.scheme, control_url.hostname, control_url.port)
                != (predict_url.scheme, predict_url.hostname, predict_url.port)
                or slot not in predict_url.path.split("/")
                or endpoint == self.audit.model["live"].endpoint
                or response.get("slot") != slot
                or response.get("model_version") != checkpoint
            ):
                raise ValueError
        except ValueError:
            raise StoreError(
                "API не подтвердил загрузку выбранной версии в отдельное развёртывание."
            ) from None
        self.audit = replace(
            self.audit, model={**self.audit.model, "restored": ModelTarget(endpoint, target.key)}
        )
        self.pending = None
        self.revision = token_hex(16)
        self.restored_version = checkpoint
        return {
            **self._verify_recovery(
                subject, "model", live, version=checkpoint, run=replace(run, model=self.audit.model)
            ),
            "recovery": {"checkpoint": checkpoint, "slot": slot},
        }
