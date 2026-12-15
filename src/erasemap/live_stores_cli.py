"""Loopback UI. Live store writes require store consent and per-request confirmation."""

from __future__ import annotations

import argparse
import json
import sys
import webbrowser
from http import HTTPStatus
from pathlib import Path
from threading import Lock
from urllib.parse import urlencode

from erasemap.continuation import TRAIN
from erasemap.live_audit_panel import MODEL_FIELDS, PROBE_FIELDS, QDRANT_FIELDS, AuditPanel
from erasemap.live_external_audit import load_external_audit
from erasemap.live_stores import (
    StoreError,
    execute,
    inspect,
    load_stores,
    prepare,
    preview,
    valid_subject,
)
from erasemap.sqlite_copy_audit import compare_sqlite_copy
from erasemap.training_audit import joint
from erasemap.transition import example
from erasemap.workspace_dashboard import _STATIC_ROUTES, serve_dashboard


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
    dashboard.add_argument("--audit-config", type=Path)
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


def build_server(port=0, stores=(), enable_delete=False, audit=None):
    if not 0 <= port <= 65535:
        raise ValueError("Invalid port")
    write_lock = Lock()
    study_lock = Lock()
    external = AuditPanel(audit)
    panel_routes = {
        "/api/audit-connect-qdrant": (
            (*QDRANT_FIELDS, "vectors", "fields"),
            external.connect_qdrant,
        ),
        "/api/audit-connect-model": (MODEL_FIELDS, external.connect_model),
        "/api/audit-probes": (PROBE_FIELDS, external.save_probes),
        "/api/audit-state": (("revision", "pin", "record", "inputs"), external.sealed_copy),
        "/api/audit-probe-set": (("subject", "input_type", "tests"), external.save_probe_set),
    }
    routes = {name: fields for name, (fields, _) in panel_routes.items()}
    routes.update(
        {
            "/api/options": (),
            "/api/training": ("start",),
            "/api/index": ("owner",),
            "/api/audit-qdrant": ("subject",),
            "/api/audit-model": ("subject",),
            "/api/audit-restore-model": ("subject", "checkpoint"),
        }
    )
    if stores:
        routes.update({"/api/inspect": ("subject",), "/api/preview": ("subject", "store")})
    if enable_delete and any(s.allow_delete for s in stores):
        routes.update(
            {"/api/prepare": ("subject",), "/api/delete": ("subject", "digest", "confirmation")}
        )

    def operate(target, args):
        if target in ("/api/index", "/api/training"):
            if not study_lock.acquire(False):
                raise StoreError("Дождитесь окончания расчёта.")
            try:
                if target == "/api/index":
                    if args["owner"] not in ("161", "1"):
                        raise StoreError("Выберите сеанс 161 или 1.")
                    return example(int(args["owner"]))
                if args["start"] not in {str(person) for person in TRAIN}:
                    raise StoreError("Выберите участника.")
                report = joint(int(args["start"]), 1, 17, 16, False)
                c = report["comparisons"]["subtraction"]
                n = report["neural"]
                valid = (
                    report["rows"]["after"] == report["rows"]["protected"] == 0
                    and report["rows"]["before"] == report["rows"]["restored"]
                    and c["exact_state"]
                    and c["exact_next_state"]
                    and n["passed"]
                    and n["results"]["replay"]["exact"]
                )
                return {
                    **report,
                    "scope": "HAR SQLite + ridge + SGD",
                    "verdict": "MATCH" if valid else "INCOMPLETE",
                }
            finally:
                study_lock.release()
        if target == "/api/options":
            return dict(
                **external.options(),
                stores=[dict(name=s.name, kind=s.kind, label=s.label) for s in stores],
                delete="/api/delete" in routes,
                participants=TRAIN,
            )
        if target.startswith("/api/audit-"):
            with external.lock:
                if target in panel_routes:
                    return panel_routes[target][1](args)
                if target.endswith("restore-model"):
                    return external.restore_model(args["subject"], args["checkpoint"])
                return external.compare(args["subject"], target.removeprefix("/api/audit-"))
        subject = args["subject"]
        with write_lock:
            if target == "/api/preview":
                return preview(stores, subject, args["store"])
            if target == "/api/prepare":
                return prepare(stores, subject)
            if target == "/api/delete":
                if args["confirmation"] != subject:
                    raise StoreError("Подтвердите ID без изменений.")
                return execute(stores, subject, args["digest"])
            return inspect(stores, subject)

    def upload(subject, stream, size):
        with external.lock:
            return external.restore_qdrant(subject, stream, size)

    def both(subject, checkpoint, revision, stream, size):
        with external.lock:
            return external.restore_both(subject, checkpoint, revision, stream, size)

    def backup(subject, name, stream):
        with write_lock:
            store = next((s for s in stores if s.name == name and s.kind == "sqlite"), None)
            if not store:
                raise StoreError("Выберите таблицу SQLite.")
            return compare_sqlite_copy(store, subject, stream)

    def error(e):
        if isinstance(e, StoreError):
            if "Plan changed" in str(e) or "Snapshot changed" in str(e):
                return HTTPStatus.CONFLICT, "Данные изменились. Проверьте их и создайте новый план."
            return HTTPStatus.BAD_REQUEST, str(e)
        if isinstance(e, ValueError):
            return (
                HTTPStatus.BAD_REQUEST,
                "Не удалось проверить данные. Проверьте формат и повторите.",
            )
        return None

    return serve_dashboard(
        port,
        "live_dashboard_assets",
        _STATIC_ROUTES,
        routes,
        operate,
        origin_required=frozenset(routes),
        error_handler=error,
        body_limits={k: 1048576 for k in panel_routes},
        snapshot_upload=upload,
        joint_upload=both,
        sqlite_upload=backup if any(s.kind == "sqlite" for s in stores) else None,
    )


def launch_dashboard(args):
    stores = load_stores(args.config) if args.config else ()
    audit = load_external_audit(args.audit_config) if args.audit_config else None
    server, origin, token = build_server(args.port, stores, args.enable_delete, audit)
    with server:
        address = f"{origin}/#" + urlencode({"token": token})
        print(address, flush=True)
        if args.open:
            webbrowser.open(address)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0
