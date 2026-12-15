"""Command line and browser entry points for explicitly registered external storage."""

from __future__ import annotations

import argparse
import csv
import json
import sqlite3
import subprocess
import sys
import webbrowser
from http import HTTPStatus
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from typing import BinaryIO
from urllib.parse import urlencode

from erasemap import (
    consensus_replay,
    fork_panel,
    gap_replay,
    live_gap,
    model_seal,
    pair_replay,
    rank_replay,
    reader_ledger,
    reader_panel,
)
from erasemap.adam_study import run_adam
from erasemap.basket import run_basket
from erasemap.catalog import trial
from erasemap.catchup_study import run_catchup
from erasemap.continuation import TRAIN, Study
from erasemap.discovery_comparison import MAX_BUDGET, compare_discovery
from erasemap.discovery_study import FAMILIES
from erasemap.label_shadow import live_trial
from erasemap.live_audit_panel import MODEL_FIELDS, PROBE_FIELDS, QDRANT_FIELDS, AuditPanel
from erasemap.live_derived_demo import model_comparison, vector_comparison
from erasemap.live_external_audit import ExternalAudit, load_external_audit
from erasemap.live_label_audit import FIELDS as LABEL_FIELDS
from erasemap.live_model_demo import model_checkpoint_demo
from erasemap.live_recovery_demo import PopulationDemo
from erasemap.live_research_demo import signed_demo, temporal_demo
from erasemap.live_stores import (
    Store,
    StoreError,
    execute,
    inspect,
    load_stores,
    prepare,
    preview,
    valid_subject,
)
from erasemap.missing_study import panel_trial
from erasemap.neural_state import SEEDS
from erasemap.recovery_comparison import sqlite_comparison
from erasemap.resilience_study import run_resilience
from erasemap.restricted_study import timed_case
from erasemap.sqlite_copy_audit import compare_sqlite_copy
from erasemap.step_demo import FIELDS as STEP_FIELDS
from erasemap.step_demo import Example
from erasemap.stream_study import run_stream
from erasemap.training_audit import joint
from erasemap.workspace_dashboard import serve_dashboard


def add_live_stores_command(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    group = commands.add_parser("live", help="inspect connected PostgreSQL, SQLite and Redis")
    group.add_argument("--config", type=Path)
    actions = group.add_subparsers(dest="live_action", required=True)
    for verb in ("inspect", "prepare", "execute"):
        command = actions.add_parser(verb)
        command.add_argument("subject")
        if verb == "execute":
            command.add_argument("--plan", required=True)
    dashboard = actions.add_parser("dashboard")
    dashboard.add_argument("--open", action="store_true")
    dashboard.add_argument("--port", type=int, default=0)
    dashboard.add_argument("--enable-delete", action="store_true")
    dashboard.add_argument("--population-demo", action="store_true")
    dashboard.add_argument("--demo-archives", type=Path)
    dashboard.add_argument("--audit-config", type=Path)
    dashboard.add_argument("--reader-ledger", type=Path, help="local recovery disclosure ledger")
    dashboard.add_argument("--comparison-kit", type=Path, help=argparse.SUPPRESS)
    group.set_defaults(handler=run_live_stores)


def run_live_stores(args: argparse.Namespace) -> int:
    action = args.live_action
    if action == "dashboard":
        return launch_dashboard(args)
    if args.config is None:
        raise ValueError("Specify --config for storage operations.")
    stores = load_stores(args.config)
    if action == "inspect":
        result = inspect(stores, args.subject)
    elif action == "prepare":
        result = prepare(stores, args.subject)
    else:
        valid_subject(args.subject)
        if not sys.stdin.isatty():
            raise ValueError("Use an interactive terminal for confirmation.")
        preview = prepare(stores, args.subject)
        if preview["plan_digest"] != args.plan or preview["unavailable_stores"]:
            raise ValueError("Plan changed or a store is unavailable. Prepare it again.")
        if not any(row["count"] and row["allow_delete"] for row in preview["stores"]):
            raise ValueError("The plan has no enabled deletions.")
        print(json.dumps(preview, ensure_ascii=False, indent=2), file=sys.stderr)
        print(f"Type DELETE {args.subject} to apply this plan.", file=sys.stderr)
        if sys.stdin.readline().rstrip("\r\n") != f"DELETE {args.subject}":
            raise ValueError("Confirmation did not match.")
        result = execute(stores, args.subject, args.plan)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return int(
            any("error" in change for change in result["changes"])
            or result["after"]["status"] != "ABSENT_IN_REGISTERED_STORES"
        )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(action == "inspect" and result["status"] != "ABSENT_IN_REGISTERED_STORES")


def launch_dashboard(args: argparse.Namespace) -> int:
    audit = (
        load_external_audit(args.audit_config)
        if getattr(args, "audit_config", None) is not None
        else None
    )
    stores = load_stores(args.config) if args.config is not None else ()
    if args.demo_archives is None:
        return _serve(args, stores, None, audit)
    if not args.population_demo or not stores:
        raise ValueError("Recovery archives are available in the population demonstration.")
    with TemporaryDirectory(prefix="erasemap-population-") as directory:
        demo = PopulationDemo(args.demo_archives, stores, Path(directory))
        return _serve(args, stores, demo, audit)


def _serve(
    args: argparse.Namespace,
    stores: tuple[Store, ...],
    demo: PopulationDemo | None,
    audit: ExternalAudit | None = None,
) -> int:
    if not 0 <= args.port <= 65535:
        raise ValueError("Dashboard port must be between 0 and 65535.")

    ledger = reader_ledger.Ledger(getattr(args, "reader_ledger", None))
    write_lock = Lock()
    comparison_lock = Lock()
    example: Example | None = None
    comparison_kit = getattr(args, "comparison_kit", None)
    if comparison_kit is not None:
        comparison_kit = comparison_kit.resolve()
        if demo is None or not (comparison_kit / "scripts/verify_recovery_offline.py").is_file():
            raise ValueError("Full comparison requires the offline demonstration kit.")
    routes = {"/api/inspect": ("subject",), "/api/preview": ("subject", "store")} if stores else {}
    if any(store.kind == "sqlite" for store in stores):
        routes["/api/sqlite-copy-options"] = ()
    if args.enable_delete and any(store.allow_delete for store in stores):
        routes["/api/prepare"] = ("subject",)
        routes["/api/delete"] = ("subject", "digest", "confirmation")

    guarded_routes = {"/api/delete"}
    external = AuditPanel(audit)
    panel_routes = {
        "/api/audit-connect-qdrant": (QDRANT_FIELDS, external.connect_qdrant),
        "/api/audit-connect-qdrant-content": (
            (*QDRANT_FIELDS, "vectors", "fields"),
            external.connect_qdrant,
        ),
        "/api/audit-recorded": ((*live_gap.FIELDS, "pin"), external.recorded_gap),
        "/api/audit-review": (("revision", "challenge", "record"), external.review_record),
        "/api/audit-state": (model_seal.FIELDS, external.sealed_copy),
        "/api/audit-gap": (live_gap.FIELDS, external.gap),
        "/api/audit-labels": (LABEL_FIELDS, external.label_pairs),
        "/api/audit-neighbours": (LABEL_FIELDS, external.neighbours),
        "/api/audit-connect-model": (MODEL_FIELDS, external.connect_model),
        "/api/audit-probes": (PROBE_FIELDS, external.save_probes),
        "/api/audit-probe-set": (("subject", "input_type", "tests"), external.save_probe_set),
    }
    routes.update({name: fields for name, (fields, _) in panel_routes.items()})
    routes.update(
        {
            "/api/audit-options": (),
            "/api/continuation": ("start", "length"),
            "/api/repair": pair_replay.FIELDS,
            "/api/forks": fork_panel.FIELDS,
            "/api/reader-prepare": reader_ledger.PREVIEW,
            "/api/reader-issue": reader_ledger.ISSUE,
            "/api/reader-local": reader_ledger.ISSUE,
            "/api/reader-import": reader_ledger.IMPORT,
            "/api/reader-example": reader_ledger.SAMPLE,
            "/api/reader-open": reader_panel.OPEN,
            "/api/consensus": consensus_replay.FIELDS,
            "/api/gap": gap_replay.FIELDS,
            "/api/rank": rank_replay.FIELDS,
            "/api/step-check": STEP_FIELDS,
            "/api/step-policy": (*STEP_FIELDS, "mode"),
            "/api/labels": ("dataset", "seed", "owner"),
            "/api/basket-index": ("source", "owner"),
            "/api/basket": ("source", "owner", "stride"),
            "/api/adam": ("dataset", "seed", "owner"),
            "/api/missing": ("dataset", "start", "first", "second"),
            "/api/restricted": ("dataset", "seed", "start", "source", "target"),
            "/api/catchup": ("dataset", "seed", "start"),
            "/api/resilience": ("dataset", "seed", "start"),
            "/api/stream": ("dataset", "seed", "start"),
            "/api/training": ("start", "length", "seed", "budget", "damage", "vector"),
            "/api/audit-qdrant": ("subject",),
            "/api/audit-model": ("subject",),
            "/api/audit-restore-model": ("subject", "checkpoint"),
        }
    )
    guarded_routes.update(
        (*panel_routes, "/api/repair", "/api/forks", "/api/reader-prepare", "/api/reader-open",
         "/api/reader-issue", "/api/reader-example", "/api/reader-local", "/api/reader-import",
         "/api/consensus", "/api/gap", "/api/rank", "/api/step-check", "/api/step-policy",
         "/api/labels", "/api/adam", "/api/basket", "/api/basket-index",
         "/api/missing", "/api/audit-restore-model",
         "/api/continuation", "/api/training", "/api/stream", "/api/resilience", "/api/catchup",
         "/api/restricted")
    )
    for action in ("prepare", "local", "issue"):
        route = "/api/reader-total-" + action
        routes[route] = routes["/api/reader-" + action]
        guarded_routes.add(route)

    if comparison_kit and (comparison_kit / "scripts/verify_isolation.py").is_file():
        routes["/api/isolated-replay"] = ()
        guarded_routes.add("/api/isolated-replay")
    if demo:
        routes.update(
            {
                "/api/reset": ("confirmation",),
                "/api/recover": ("subject", "scenario"),
                "/api/model": ("scenario",),
                "/api/recovery-comparison": (),
                "/api/discovery": ("budget", "family", "objective"),
                "/api/signed": ("scenario",),
                "/api/vector": ("subject",),
                "/api/learning": ("subject",),
                "/api/model-checkpoint-demo": ("subject",),
            }
        )
        guarded_routes.update(("/api/reset", "/api/recovery-comparison", "/api/discovery"))
    if comparison_kit is not None:
        routes["/api/full-recovery-comparison"] = ()
        routes["/api/qdrant-rehearsal"] = ()
        guarded_routes.update(("/api/full-recovery-comparison", "/api/qdrant-rehearsal"))
        if (comparison_kit / "experiments/run_har_qdrant.py").is_file():
            routes["/api/continuation-vector"] = ("start", "length")
            guarded_routes.add("/api/continuation-vector")

    def operate(target: str, arguments: dict[str, str]) -> dict[str, object]:
        nonlocal example
        if target.startswith("/api/reader-"):
            if not comparison_lock.acquire(blocking=False):
                raise StoreError("Дождитесь завершения предыдущего расчёта.")
            try:
                if target == "/api/reader-open":
                    return reader_panel.receive(arguments)
                return ledger.handle(target.removeprefix("/api/reader-"), arguments)
            except reader_ledger.Changed as error:
                raise StoreError("История, таблица или параметры изменились. Проверьте "
                                 "исходную таблицу и заново рассчитайте план.") from error
            except (reader_ledger.LedgerError, sqlite3.Error, OSError) as error:
                raise StoreError("История выдач недоступна. Проверьте файл журнала и "
                                 "права доступа. Выдача остановлена.") from error
            except (ValueError, EOFError, csv.Error, subprocess.TimeoutExpired) as error:
                raise StoreError(
                    "Проверьте файл, SHA-256 и установленную версию программы."
                    if target in ("/api/reader-open", "/api/reader-import")
                    else "Проверьте параметры, номера участников и формат исходной таблицы."
                ) from error
            finally:
                comparison_lock.release()
        if target in ("/api/repair", "/api/forks"):
            if not comparison_lock.acquire(blocking=False):
                raise StoreError("Дождитесь завершения предыдущей проверки.")
            try:
                if target == "/api/forks":
                    return fork_panel.inspect_case(arguments)
                return pair_replay.inspect_case(arguments)
            except (
                ValueError, OSError, EOFError, csv.Error, ArithmeticError, RecursionError
            ) as error:
                if target == "/api/forks" and arguments.get("fault") == "packet":
                    raise StoreError(
                        "Проверьте таблицу, пакет «Только общая сумма», SHA-256 и исключения."
                    ) from error
                raise StoreError(
                    "Проверьте заголовок CSV и номера участников от 1 до 10. "
                    "Нужны целые признаки и хотя бы два класса от 1 без пропусков."
                    if arguments.get("dataset") == "csv"
                    else "Проверка прервана. Проверьте параметры и файлы данных."
                ) from error
            finally:
                comparison_lock.release()
        if target in ("/api/gap", "/api/consensus", "/api/rank"):
            try:
                if target == "/api/rank":
                    return rank_replay.inspect_case(arguments)
                if target == "/api/consensus":
                    return consensus_replay.inspect_case(arguments)
                return gap_replay.inspect_case(arguments)
            except (ValueError, EOFError, OSError) as error:
                raise StoreError("Проверьте параметры опыта и целостность файлов.") from error
        if target in ("/api/step-check", "/api/step-policy"):
            with comparison_lock:
                if example is None:
                    raise StoreError("Сначала запустите проверку по ответам.")
                try:
                    return example.inspect(arguments)
                except ValueError as error:
                    raise StoreError("Сценарий изменился. Запустите проверку заново.") from error
        if target in ("/api/basket", "/api/basket-index"):
            if not comparison_lock.acquire(blocking=False):
                raise StoreError("Дождитесь завершения предыдущей проверки.")
            try:
                if (arguments["source"] not in ("click", "retail")
                        or arguments.get("stride","1") not in ("0", "1", "4")
                        or arguments["owner"] not in {str(k) for k in range(1, 604)}):
                    raise ValueError("Invalid selection")
                if target == "/api/basket-index":
                    return trial(arguments["source"], int(arguments["owner"])).report
                return run_basket(arguments["source"], int(arguments["owner"]),
                                  int(arguments["stride"]))
            except (OSError, EOFError, ValueError, ArithmeticError, KeyError) as error:
                raise StoreError("Проверьте номер и целостность данных опыта.") from error
            finally:
                comparison_lock.release()
        if target in ("/api/labels", "/api/adam"):
            dataset, seed, owner = arguments["dataset"], arguments["seed"], arguments["owner"]
            owners = TRAIN if dataset == "har" else tuple(range(1, 25))
            if (
                dataset not in ("har", "emg") or seed not in {str(s) for s in SEEDS}
                or owner not in {str(o) for o in owners}
            ):
                raise StoreError("Выберите набор, участника и начальные веса из списка.")
            if not comparison_lock.acquire(blocking=False):
                raise StoreError("Проверка уже идёт. Дождитесь результата.")
            try:
                if target == "/api/labels":
                    example = None
                    result = live_trial(dataset, int(seed), int(owner), keep_bank=True)
                    example = Example.from_trial(result)
                    result["revision"] = example.revision
                    return result
                return run_adam(dataset, int(seed), int(owner))
            except (OSError, ValueError, ArithmeticError, EOFError) as error:
                raise StoreError("Проверка Adam прервана. Проверьте файлы набора.") from error
            finally:
                comparison_lock.release()
        if target in ("/api/missing", "/api/isolated-replay"):
            if not comparison_lock.acquire(blocking=False):
                raise StoreError("Проверка уже идёт. Дождитесь результата.")
            try:
                if target == "/api/missing":
                    if arguments["start"] not in {str(i) for i in range(8)}:
                        raise ValueError("Invalid order")
                    return panel_trial(arguments["dataset"], int(arguments["start"]),
                                       arguments["first"], arguments["second"])
                assert comparison_kit is not None
                with TemporaryDirectory(prefix="erasemap-isolated-") as temp:
                    path = Path(temp) / "report.json"
                    job = subprocess.run(
                        [sys.executable, "-m", "scripts.verify_isolation",
                         "--example", "--output", str(path)],
                        cwd=comparison_kit, timeout=240, capture_output=True, check=False,
                    )
                    if job.returncode:
                        raise StoreError(
                            "Изоляция не подтверждена. Проверьте Docker и состав комплекта."
                        )
                    result = json.loads(path.read_bytes())
                    if (not isinstance(result, dict)
                            or result.get("schema") != "erasemap.isolation.v1"):
                        raise ValueError("Incomplete result")
                    return result
            except StoreError:
                raise
            except (OSError, ValueError, EOFError, subprocess.TimeoutExpired) as error:
                raise StoreError(
                    "Проверка не завершена. Проверьте выбор блоков и файлы комплекта."
                ) from error
            finally:
                comparison_lock.release()
        if target in ("/api/stream", "/api/resilience", "/api/catchup", "/api/restricted"):
            dataset, seed, start = arguments["dataset"], arguments["seed"], arguments["start"]
            if (
                dataset not in ("emg", "har") or seed not in {str(s) for s in SEEDS}
                or start not in {str(i) for i in range(8)}
            ):
                raise StoreError("Выберите набор, порядок удалений и начальные веса из списка.")
            if not comparison_lock.acquire(blocking=False):
                raise StoreError("Проверка уже идёт. Дождитесь результата.")
            try:
                if target == "/api/restricted":
                    a, b = arguments["source"], arguments["target"]
                    if (b not in {str(i) for i in range(1, 6)}
                            or a not in {str(i) for i in range(int(b))}):
                        raise StoreError("Выберите копию, которая старше нужной версии.")
                    return timed_case(dataset, int(seed), int(start), int(a), int(b))
                operation = {
                    "/api/stream": run_stream, "/api/resilience": run_resilience,
                    "/api/catchup": run_catchup,
                }[target]
                return operation(dataset, int(seed), int(start))
            except StoreError:
                raise
            except (OSError, ValueError, EOFError) as error:
                raise StoreError(
                    "Ошибка истории обучения. Проверьте целостность комплекта."
                ) from error
            finally:
                comparison_lock.release()
        if target in ("/api/continuation", "/api/continuation-vector", "/api/training"):
            start, length = arguments["start"], arguments["length"]
            if start not in {str(i) for i in TRAIN} or length not in {"1", "2", "3", "4", "5"}:
                raise StoreError("Выберите участника из списка и число удалений от 1 до 5.")
            if not comparison_lock.acquire(blocking=False):
                raise StoreError("Проверка уже идёт. Дождитесь результата.")
            try:
                if target == "/api/continuation":
                    return Study().run(int(start), int(length))
                flags = []
                if target == "/api/training":
                    seed, budget = arguments["seed"], arguments["budget"]
                    damage, vector = arguments["damage"], arguments["vector"]
                    if (
                        seed not in {str(v) for v in SEEDS}
                        or budget not in {str(v) for v in range(17)}
                        or (budget == "0" and damage == "yes")
                        or damage not in {"yes", "no"}
                        or vector not in {"yes", "no"}
                    ):
                        raise StoreError("Проверьте настройки обучения и число сохранённых копий.")
                    if vector == "no":
                        return joint(
                            int(start), int(length), int(seed), int(budget), damage == "yes"
                        )
                    if "/api/continuation-vector" not in routes:
                        raise StoreError("Для опыта Qdrant запустите полный комплект.")
                    flags = ["--seed", seed, "--budget", budget]
                    if damage == "yes":
                        flags.append("--damage")
                assert comparison_kit is not None
                with TemporaryDirectory(prefix="erasemap-har-") as tmp:
                    record = Path(tmp) / "case.json"
                    job = subprocess.run(
                        [
                            sys.executable,
                            "-m",
                            "experiments.run_har_qdrant",
                            *flags,
                            "--start",
                            start,
                            "--length",
                            length,
                            "--output",
                            str(record),
                        ],
                        cwd=comparison_kit,
                        capture_output=True,
                        check=False,
                        timeout=300,
                    )
                    if job.returncode:
                        raise StoreError(
                            "Опыт не завершён. Проверьте Docker и целостность комплекта. "
                            "Также можно проверить модель только через SQLite."
                        )
                    outcome: dict[str, object] = json.loads(record.read_bytes())
                    if "vector_replay" not in outcome or (flags and "neural" not in outcome):
                        raise StoreError("Подтверждение от Qdrant отсутствует.")
                    return outcome
            except subprocess.TimeoutExpired:
                raise StoreError("Проверка Qdrant превысила пять минут.") from None
            except StoreError:
                raise
            except (OSError, EOFError, ValueError, sqlite3.Error) as exc:
                raise StoreError("Расчёт прерван. Проверьте установку и данные UCI HAR.") from exc
            finally:
                comparison_lock.release()
        if target == "/api/sqlite-copy-options":
            return {
                "stores": [
                    {"name": store.name, "label": store.label, "table": store.table}
                    for store in stores
                    if store.kind == "sqlite"
                ]
            }
        if target.startswith("/api/audit-"):
            with external.lock:
                if target in panel_routes:
                    return panel_routes[target][1](arguments)
                if target == "/api/audit-options":
                    return external.options()
                if target == "/api/audit-restore-model":
                    return external.restore_model(arguments["subject"], arguments["checkpoint"])
                return external.compare(arguments["subject"], target.removeprefix("/api/audit-"))
        if demo is None:
            return dispatch(target, arguments, stores)
        if target == "/api/recovery-comparison":
            return sqlite_comparison()
        if target == "/api/discovery":
            budget = arguments["budget"]
            family = arguments["family"]
            objective = arguments["objective"]
            if (
                budget not in {str(i) for i in range(MAX_BUDGET + 1)}
                or (family != "all" and family not in FAMILIES)
                or objective not in ("return", "class")
            ):
                raise StoreError("Выберите сценарий и целый бюджет от 0 до 30.")
            if not comparison_lock.acquire(blocking=False):
                raise StoreError("Сравнение уже выполняется. Дождитесь результата.")
            try:
                return compare_discovery(int(budget), family, objective)
            finally:
                comparison_lock.release()
        if target in ("/api/full-recovery-comparison", "/api/qdrant-rehearsal"):
            qdrant_only = target == "/api/qdrant-rehearsal"
            assert comparison_kit is not None
            if not comparison_lock.acquire(blocking=False):
                raise StoreError("Полное сравнение уже выполняется.")
            try:
                with TemporaryDirectory(prefix="erasemap-panel-comparison-") as directory:
                    report = Path(directory) / "report.json"
                    run = subprocess.run(
                        [
                            sys.executable,
                            "-m",
                            "scripts.verify_recovery_offline",
                            "--output",
                            str(report),
                            "--qdrant-only" if qdrant_only else "--receipt-stdout",
                        ],
                        cwd=comparison_kit,
                        capture_output=True,
                        timeout=300,
                        check=False,
                    )
                    if run.returncode:
                        if b"Docker" in run.stderr:
                            raise StoreError(
                                "Проверьте Docker в режиме Linux-контейнеров и повторите запуск."
                            )
                        raise StoreError(
                            "Полное сравнение не завершилось. Проверьте офлайн-комплект."
                        )
                    if qdrant_only:
                        if not report.is_file():
                            raise StoreError("Обновите комплект для запуска проверки Qdrant.")
                        data = json.loads(report.read_bytes())
                        if not isinstance(data, dict) or "same_ids" not in data:
                            raise StoreError("Нет результата сравнения содержимого Qdrant.")
                        return data
                    return {
                        "report_json": report.read_bytes().decode("utf-8"),
                        "receipt_json": run.stdout.decode("utf-8"),
                    }
            except subprocess.TimeoutExpired:
                raise StoreError("Истекло время полного сравнения.") from None
            except StoreError:
                raise
            except (OSError, ValueError):
                raise StoreError("Ошибка запуска или чтения отчёта сравнения.") from None
            finally:
                comparison_lock.release()
        with write_lock:
            if target == "/api/reset":
                if arguments["confirmation"] != "reset":
                    raise StoreError("Confirmation did not match.")
                demo.reset()
                return {"reset": True}
            if target == "/api/recover":
                return demo.recover(
                    arguments["subject"], missing=arguments["scenario"] == "missing"
                )
            if target == "/api/model":
                return temporal_demo()
            if target == "/api/signed":
                return signed_demo(demo.root)
            if target == "/api/model-checkpoint-demo":
                return model_checkpoint_demo(demo, arguments["subject"].upper())
            if target in {"/api/vector", "/api/learning"}:
                subject = arguments["subject"].upper()
                valid_subject(subject)
                before, after = demo.population_comparison(subject)
                compare = vector_comparison if target == "/api/vector" else model_comparison
                return compare(subject, before, after)
            return dispatch(target, arguments, demo.active)

    def dispatch(
        target: str,
        arguments: dict[str, str],
        active: tuple[Store, ...],
    ) -> dict[str, object]:
        subject = arguments["subject"]
        if target == "/api/preview":
            return preview(active, subject, arguments["store"])
        if target == "/api/prepare":
            return prepare(active, subject)
        if target == "/api/delete":
            if arguments["confirmation"] != subject:
                raise StoreError("Confirmation did not match.")
            if demo is not None:
                return demo.delete(subject, arguments["digest"])
            with write_lock:
                return execute(active, subject, arguments["digest"])
        return {
            **inspect(active, subject),
            "delete_enabled": "/api/delete" in routes,
            "recovery_ready": demo is not None and subject in demo.completed,
        }

    def map_error(error: Exception) -> tuple[HTTPStatus, str] | None:
        if isinstance(error, StoreError):
            return HTTPStatus.CONFLICT, str(error)
        return None

    def restore_snapshot(subject: str, snapshot: BinaryIO, size: int) -> dict[str, object]:
        with external.lock:
            return external.restore_qdrant(subject, snapshot, size)

    def restore_both(
        subject: str, checkpoint: str, revision: str, snapshot: BinaryIO, size: int
    ) -> dict[str, object]:
        with external.lock:
            return external.restore_both(subject, checkpoint, revision, snapshot, size)

    def compare_copy(subject: str, name: str, snapshot: BinaryIO) -> dict[str, object]:
        with write_lock:
            active = demo.active if demo is not None else stores
            store = next((item for item in active if item.name == name), None)
            if store is None:
                raise StoreError("Выберите подключённое хранилище.")
            return compare_sqlite_copy(store, subject, snapshot)

    server, origin, token = serve_dashboard(
        args.port,
        ".",
        {
            "/": ("live_dashboard_assets/index.html", "text/html; charset=utf-8"),
            "/app.js": ("live_dashboard_assets/app.js", "text/javascript; charset=utf-8"),
            "/onnx/reference.json": (
                "live_dashboard_assets/population_onnx/reference.json",
                "application/json",
            ),
            "/continuation.js": ("live_dashboard_assets/continuation.js", "text/javascript"),
            "/reader.js": ("live_dashboard_assets/reader.js", "text/javascript"),
            "/forks.js": ("live_dashboard_assets/forks.js", "text/javascript"),
            "/repair.js": ("live_dashboard_assets/repair.js", "text/javascript"),
            "/consensus.js": ("live_dashboard_assets/consensus.js", "text/javascript"),
            "/gap.js": ("live_dashboard_assets/gap.js", "text/javascript"),
            "/labels.js": ("live_dashboard_assets/labels.js", "text/javascript"),
            "/basket.js": ("live_dashboard_assets/basket.js", "text/javascript"),
            "/adam.js": ("live_dashboard_assets/adam.js", "text/javascript"),
            "/missing.js": ("live_dashboard_assets/missing.js", "text/javascript"),
            "/stream.js": ("live_dashboard_assets/stream.js", "text/javascript"),
            "/onnx.js": ("live_dashboard_assets/onnx.js", "text/javascript"),
            "/onnx-worker.js": ("live_dashboard_assets/onnx-worker.js", "text/javascript"),
            "/onnx-check.mjs": ("live_dashboard_assets/onnx-check.mjs", "text/javascript"),
            **{
                f"/ort/{name}": (f"live_dashboard_assets/ort/{name}.gz", mime)
                for name, mime in (
                    ("ort.wasm.min.mjs", "text/javascript"),
                    ("ort-wasm-simd-threaded.mjs", "text/javascript"),
                    ("ort-wasm-simd-threaded.wasm", "application/wasm"),
                )
            },
            **{
                f"/onnx/{name}.onnx": (
                    f"live_dashboard_assets/population_onnx/{name}.onnx",
                    "application/octet-stream",
                )
                for name in ("working", "archive")
            },
            "/report.js": ("live_dashboard_assets/report.js", "text/javascript; charset=utf-8"),
            "/app.css": ("workspace_dashboard_assets/app.css", "text/css; charset=utf-8"),
            "/live.css": ("live_dashboard_assets/app.css", "text/css; charset=utf-8"),
        },
        routes,
        operate,
        origin_required=frozenset(guarded_routes),
        wasm_worker="/onnx-worker.js",
        error_handler=map_error,
        body_limits={
            "/api/repair": 1_600_000,
            "/api/forks": 1_700_000,
            **{"/api/reader-total-" + k: 1_600_000 for k in ("prepare", "local", "issue")},
            "/api/reader-prepare": 1_600_000,
            "/api/reader-issue": 1_600_000,
            "/api/reader-local": 1_600_000,
            "/api/reader-import": 2_440_000,
            "/api/reader-open": 820_000,
            **dict.fromkeys(panel_routes, 128 * 1024),
            "/api/audit-probe-set": 1024 * 1024,
        },
        snapshot_upload=restore_snapshot,
        joint_upload=restore_both,
        sqlite_upload=compare_copy if "/api/sqlite-copy-options" in routes else None,
    )
    with server:
        fragment = {"token": token}
        if args.population_demo:
            fragment.update(dataset="population", recovery=str(int(demo is not None)))
        if comparison_kit is not None:
            fragment["full_comparison"] = "1"
            if "/api/isolated-replay" in routes:
                fragment["isolated"] = "1"
            if "/api/continuation-vector" in routes:
                fragment["har_vector"] = "1"
        fragment.update(audit="1", stores=str(int(bool(stores))))
        if "/api/sqlite-copy-options" in routes:
            fragment["sqlite_copy"] = "1"
        address = f"{origin}/#{urlencode(fragment) if len(fragment) > 1 else token}"
        print(address, flush=True)
        if args.open:
            webbrowser.open(address)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0
