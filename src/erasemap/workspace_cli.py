"""Operator commands for an EraSeMap-managed workspace."""

from __future__ import annotations

import argparse
import json
import os
import sys
import webbrowser
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from erasemap.recovery_journal import MAX_JOURNAL_BYTES, journal_sha256
from erasemap.rehearsal import rehearse, rehearse_inventory
from erasemap.workspace import LocalErasureWorkspace
from erasemap.workspace_demo import seed_demo


def add_workspace_command(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    workspace = commands.add_parser("workspace", help="manage or serve a local erasure workspace")
    workspace.add_argument("--db", type=Path, help="path to a live workspace database")
    actions = workspace.add_subparsers(dest="workspace_action", required=True)
    actions.add_parser("init", help="create a new workspace")
    actions.add_parser("demo", help="create a workspace with two synthetic subjects")
    put = actions.add_parser("put", help="import a local UTF-8 record")
    put.add_argument("subject_id")
    put.add_argument("record_id")
    put.add_argument("--file", type=Path, required=True)
    actions.add_parser("snapshot", help="refresh the managed recovery snapshot")
    actions.add_parser("replay", help="apply the managed snapshot with the deletion journal")
    backup = actions.add_parser("backup", help="write a consistent full SQLite backup")
    backup.add_argument("--output", type=Path, required=True)
    rehearsal = actions.add_parser("rehearse", help="compare a private restore and replay")
    rehearsal_inputs = rehearsal.add_mutually_exclusive_group(required=True)
    rehearsal_inputs.add_argument("--backup", type=Path)
    rehearsal_inputs.add_argument(
        "--inventory", type=Path, help="JSON manifest of backups to check"
    )
    restore = actions.add_parser("restore", help="restore a full backup using a deletion journal")
    restore.add_argument("--backup", type=Path, required=True)
    restore.add_argument("--output", type=Path, required=True)
    restore.add_argument("--journal", type=Path, help="signed journal for recovery without --db")
    restore.add_argument("--public-key", type=Path, help="trusted Ed25519 public key in PEM")
    restore.add_argument("--expected-journal-sha256", help="trusted exact sha256: checkpoint")
    restore.add_argument(
        "--require-backup-binding",
        action="store_true",
        help="require a signed checkpoint that authenticates the exact backup bytes",
    )
    export = actions.add_parser("journal-export", help="export the executed ledger as signed data")
    export.add_argument("--private-key", type=Path, required=True, help="Ed25519 private PEM key")
    export.add_argument("--output", type=Path, required=True)
    export.add_argument("--backup", type=Path, help="bind a specific SQLite backup to the journal")
    for name, description in (
        ("inspect", "count registered copies without reading their contents"),
        ("prepare", "create a deletion plan for local review"),
    ):
        actions.add_parser(name, help=description).add_argument("subject_id")
    for name, description in (
        ("status", "show a plan and its execution state"),
        ("approve", "confirm an exact plan in an interactive terminal"),
        ("execute", "execute an approved plan"),
        ("verify", "check current registered copies and recovery eligibility"),
    ):
        actions.add_parser(name, help=description).add_argument("plan_id")
    actions.add_parser("serve", help="serve scoped workspace tools over MCP stdio")
    actions.add_parser("mcp-config", help="print a local MCP client configuration")
    dashboard = actions.add_parser("dashboard", help="open the local browser workspace")
    dashboard.add_argument("--port", type=int, default=0, help="local port or 0 to select one")
    dashboard.add_argument("--open", action="store_true", help="open the dashboard in a browser")
    dashboard.add_argument(
        "--demo-hints", action="store_true", help="show synthetic subject shortcuts"
    )
    dashboard.add_argument(
        "--rehearsal-backup", type=Path, help="enable comparison using this existing backup"
    )
    dashboard.add_argument("--inventory", type=Path, help="check the declared backup inventory")
    demo_dashboard = actions.add_parser("dashboard-demo", help="open a resettable browser example")
    demo_dashboard.add_argument("--open", action="store_true", help="open the example in a browser")
    workspace.set_defaults(handler=run_workspace_command)


def _approve(workspace: LocalErasureWorkspace, plan_id: str) -> dict[str, object]:
    if not sys.stdin.isatty():
        raise ValueError("approve requires an interactive local terminal")
    plan = workspace.plan(plan_id)
    subject = plan["subject_id"]
    digest = plan["plan_digest"]
    if not isinstance(subject, str) or not isinstance(digest, str):
        raise ValueError("invalid deletion plan")
    print(json.dumps(plan, ensure_ascii=False, indent=2), file=sys.stderr)
    print(f"To authorize this plan, type DELETE {subject} and press Enter.", file=sys.stderr)
    if sys.stdin.readline().rstrip("\r\n") != f"DELETE {subject}":
        raise ValueError("confirmation did not match the displayed subject")
    return workspace.approve(plan_id, digest)


def _export_journal(
    workspace: LocalErasureWorkspace, args: argparse.Namespace
) -> dict[str, object]:
    try:
        private_key = serialization.load_pem_private_key(args.private_key.read_bytes(), None)
    except (TypeError, UnsupportedAlgorithm):
        raise ValueError("Use an unencrypted local Ed25519 private PEM key for export.") from None
    if not isinstance(private_key, Ed25519PrivateKey):
        raise ValueError("Journal signing requires an Ed25519 private key.")
    raw = workspace.export_recovery_journal(private_key, backup_path=args.backup)
    output: Path = args.output
    with TemporaryDirectory(prefix=".erasemap-journal-", dir=output.parent) as directory:
        staged = Path(directory) / "journal.json"
        with os.fdopen(
            os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"
        ) as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(staged, output)
    return {"output": str(output), "journal_sha256": journal_sha256(raw)}


def _restore_from_export(args: argparse.Namespace) -> dict[str, object] | None:
    options = (args.journal, args.public_key, args.expected_journal_sha256)
    if all(option is None for option in options):
        if args.require_backup_binding:
            raise ValueError("--require-backup-binding requires a signed recovery journal.")
        return None
    if args.db is not None or any(option is None for option in options):
        raise ValueError(
            "Offline restore requires --journal, --public-key and "
            "--expected-journal-sha256 together, without --db."
        )
    try:
        public_key = serialization.load_pem_public_key(args.public_key.read_bytes())
    except UnsupportedAlgorithm:
        raise ValueError("Journal verification requires a supported Ed25519 public key.") from None
    if not isinstance(public_key, Ed25519PublicKey):
        raise ValueError("Journal verification requires an Ed25519 public key.")
    with args.journal.open("rb") as source:
        raw = source.read(MAX_JOURNAL_BYTES + 1)
    return LocalErasureWorkspace.restore_from_journal(
        args.backup,
        args.output,
        raw_journal=raw,
        public_key=public_key,
        expected_sha256=args.expected_journal_sha256,
        require_backup_binding=args.require_backup_binding,
    )


def _serve_dashboard(server: ThreadingHTTPServer, url: str, open_browser: bool) -> int:
    with server:
        print(url, flush=True)
        if open_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return 0
    return 0


def run_workspace_command(args: argparse.Namespace) -> int:
    action = args.workspace_action
    if action == "restore":
        restored = _restore_from_export(args)
        if restored is not None:
            print(json.dumps(restored, ensure_ascii=False, indent=2))
            return 0
    if action == "dashboard-demo":
        from erasemap.workspace_dashboard import dashboard_session

        with TemporaryDirectory(prefix="erasemap-dashboard-") as directory:
            server, url = dashboard_session(None, example_root=Path(directory))
            return _serve_dashboard(server, url, args.open)
    if args.db is None:
        raise ValueError("This workspace command requires --db.")
    if action == "rehearse":
        report = (
            rehearse_inventory(args.db, args.inventory)
            if args.inventory is not None
            else rehearse(args.db, args.backup)
        )
        print(json.dumps(report, indent=2))
        return 0 if report["verdict"] == "PASS" else 1
    if action == "dashboard":
        from erasemap.workspace_dashboard import dashboard_session

        server, url = dashboard_session(
            args.db,
            port=args.port,
            demo_hints=args.demo_hints,
            rehearsal_backup=args.rehearsal_backup,
            archive_inventory=args.inventory,
        )
        return _serve_dashboard(server, url, args.open)
    if action == "serve":
        from erasemap.workspace_mcp import serve

        serve(args.db)
        return 0

    result: dict[str, object]
    if action in {"init", "demo"}:
        workspace = LocalErasureWorkspace.initialize(args.db)
        result = {"database": str(args.db)}
        if action == "demo":
            result.update(
                subject_id="demo-subject",
                retained_subject_id="demo-retained",
                snapshot_count=seed_demo(workspace),
            )
    else:
        workspace = LocalErasureWorkspace(args.db)
        match action:
            case "put":
                try:
                    payload = args.file.read_text(encoding="utf-8")
                except UnicodeError:
                    raise ValueError("record file must contain UTF-8 text") from None
                workspace.put(args.subject_id, args.record_id, payload)
                result = workspace.inspect(args.subject_id)
            case "snapshot":
                result = {"snapshot_count": workspace.snapshot()}
            case "replay":
                result = {"replayed_count": workspace.replay()}
            case "backup":
                result = workspace.backup(args.output)
            case "restore":
                result = workspace.restore(args.backup, args.output)
            case "journal-export":
                result = _export_journal(workspace, args)
            case "inspect":
                result = workspace.inspect(args.subject_id)
            case "prepare":
                result = workspace.prepare(args.subject_id)
            case "status":
                result = workspace.plan(args.plan_id)
            case "approve":
                result = _approve(workspace, args.plan_id)
            case "execute":
                result = workspace.execute(args.plan_id)
            case "verify":
                result = workspace.verify(args.plan_id)
            case "mcp-config":
                result = {
                    "mcpServers": {
                        "erasemap": {
                            "type": "stdio",
                            "command": sys.executable,
                            "args": [
                                "-m",
                                "erasemap.cli",
                                "workspace",
                                "--db",
                                str(args.db.resolve()),
                                "serve",
                            ],
                        },
                    },
                }
            case _:
                raise ValueError("unknown workspace command")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if action == "verify" and result.get("verdict") != "COMPLETE_WITHIN_ENVELOPE":
        return 1
    return 0
