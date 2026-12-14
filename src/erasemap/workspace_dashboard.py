"""A loopback-only browser interface to one local erasure workspace."""

from __future__ import annotations

import gzip
import json
import secrets
import shlex
import sys
from collections.abc import Callable
from contextlib import nullcontext, suppress
from hmac import compare_digest
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from tempfile import TemporaryFile
from threading import Lock
from typing import BinaryIO
from urllib.parse import urlencode

from erasemap.rehearsal import rehearse, rehearse_inventory
from erasemap.workspace import LocalErasureWorkspace, WorkspaceError
from erasemap.workspace_demo import DashboardExample

_LOOPBACK = "127.0.0.1"
_MAX_BODY_BYTES = 2048
_STATIC_ROUTES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
}
_CONTENT_SECURITY_POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
_WORKSPACE_ERRORS = {
    "Use an opaque local subject reference of 1 to 128 characters.": HTTPStatus.BAD_REQUEST,
    "The erasure plan identifier is invalid.": HTTPStatus.BAD_REQUEST,
    "The erasure plan was not found.": HTTPStatus.NOT_FOUND,
    "The archive inventory could not be read.": HTTPStatus.BAD_REQUEST,
    "The selected plan is missing from the captured deletion journal.": HTTPStatus.CONFLICT,
    "The approval digest does not match the erasure plan.": HTTPStatus.CONFLICT,
    "Execute the selected plan before rehearsing recovery.": HTTPStatus.CONFLICT,
    "No registered records were found for this subject.": HTTPStatus.NOT_FOUND,
    "The erasure plan requires approval in the local CLI.": HTTPStatus.CONFLICT,
    "The subject already has a deletion tombstone.": HTTPStatus.CONFLICT,
    "The erasure plan is outside its approval window. Prepare a new plan.": HTTPStatus.CONFLICT,
    "The workspace data changed after preparation. Prepare a new plan.": HTTPStatus.CONFLICT,
}
_WORKSPACE_FAILURE = "The local workspace could not complete this operation."


def _approval_command(db_path: Path, plan_id: str) -> str:
    return shlex.join(
        [
            sys.executable,
            "-m",
            "erasemap.cli",
            "workspace",
            "--db",
            str(db_path),
            "approve",
            plan_id,
        ]
    )


def dashboard_session(
    db_path: Path | None,
    *,
    port: int = 0,
    demo_hints: bool = False,
    rehearsal_backup: Path | None = None,
    example_root: Path | None = None,
    archive_inventory: Path | None = None,
) -> tuple[ThreadingHTTPServer, str]:
    """Bind a new local browser session and return its server and capability URL."""
    if not 0 <= port <= 65535:
        raise ValueError("Dashboard port must be between 0 and 65535.")
    if (db_path is None) == (example_root is None):
        raise ValueError("Choose a workspace or a separate demonstration directory.")
    example = DashboardExample(example_root) if example_root is not None else None
    initial_database = example.database if example is not None else db_path
    assert initial_database is not None
    database = initial_database.absolute()
    workspace = example.workspace if example is not None else LocalErasureWorkspace(database)
    demo_lock = Lock() if example is not None else None
    backup = example.backup if example is not None else rehearsal_backup
    if backup is not None:
        backup = backup.absolute()
    routes = {
        "/api/inspect": ("subject_id", "inspect"),
        "/api/prepare": ("subject_id", "prepare"),
        "/api/status": ("plan_id", "plan"),
        "/api/execute": ("plan_id", "execute"),
        "/api/verify": ("plan_id", "verify"),
    }
    if backup is not None:
        routes["/api/rehearse"] = ("plan_id", "")
    if archive_inventory is not None:
        archive_inventory = archive_inventory.absolute()
    if example is not None:
        routes["/api/restart-example"] = ("scenario", "")
    if example is not None or archive_inventory is not None:
        routes["/api/check-archives"] = ("plan_id", "")

    def operate(
        target: str, route: tuple[str, str] | None, arguments: dict[str, str]
    ) -> dict[str, object]:
        nonlocal example, database, workspace, backup
        with demo_lock if demo_lock is not None else nullcontext():
            if target == "/api/restart-example":
                assert example_root is not None and example is not None
                fresh = DashboardExample(example_root)
                previous = example
                example, database, workspace, backup = (
                    fresh,
                    fresh.database,
                    fresh.workspace,
                    fresh.backup,
                )
                previous.close()
                return workspace.inspect("demo-subject")
            if target in {"/api/rehearse", "/api/check-archives"}:
                plan_id = arguments["plan_id"]
                if workspace.plan(plan_id)["state"] != "executed":
                    raise WorkspaceError("Execute the selected plan before rehearsing recovery.")
                if target == "/api/check-archives":
                    manifest = example.inventory if example is not None else archive_inventory
                    assert manifest is not None
                    try:
                        return rehearse_inventory(database, manifest, plan_id=plan_id)
                    except WorkspaceError:
                        raise
                    except ValueError:
                        raise WorkspaceError("The archive inventory could not be read.") from None
                assert backup is not None
                return rehearse(database, backup, plan_id=plan_id)
            if route is None:
                return workspace.execute(
                    arguments["plan_id"], confirmed_digest=arguments["plan_digest"]
                )
            field, name = route[0], route[1]
            operations: dict[str, Callable[[str], dict[str, object]]] = {
                "inspect": workspace.inspect,
                "prepare": workspace.prepare,
                "plan": workspace.plan,
                "execute": workspace.execute,
                "verify": workspace.verify,
            }
            result = operations[name](arguments[field])
            if name in {"prepare", "plan"}:
                entry_id = result["plan_id"]
                assert isinstance(entry_id, str)
                result["approval_command"] = _approval_command(database, entry_id)
            return result

    actions: dict[str, tuple[str, ...]] = {path: (field,) for path, (field, _) in routes.items()}
    actions["/api/confirm-delete"] = ("plan_id", "plan_digest")
    server, origin, token = serve_dashboard(
        port,
        "workspace_dashboard_assets",
        _STATIC_ROUTES,
        actions,
        lambda path, arguments: operate(path, routes.get(path), arguments),
        origin_required=frozenset({"/api/confirm-delete", "/api/restart-example"}),
    )
    fragment = token
    if demo_hints or backup is not None or example is not None or archive_inventory is not None:
        fragment = urlencode(
            {
                "token": token,
                "demo": int(demo_hints or example is not None),
                "rehearse": int(backup is not None),
                "example": int(example is not None),
                "inventory": int(example is not None or archive_inventory is not None),
            }
        )
    return server, f"{origin}/#{fragment}"


def serve_dashboard(
    port: int,
    asset_directory: str,
    static_routes: dict[str, tuple[str, str]],
    routes: dict[str, tuple[str, ...]],
    operate: Callable[[str, dict[str, str]], dict[str, object]],
    *,
    origin_required: frozenset[str] = frozenset(),
    wasm_worker: str | None = None,
    error_handler: Callable[[Exception], tuple[HTTPStatus, str] | None] | None = None,
    body_limits: dict[str, int] | None = None,
    snapshot_upload: Callable[[str, BinaryIO, int], dict[str, object]] | None = None,
    joint_upload: Callable[[str, str, str, BinaryIO, int], dict[str, object]] | None = None,
    sqlite_upload: Callable[[str, str, BinaryIO], dict[str, object]] | None = None,
) -> tuple[ThreadingHTTPServer, str, str]:
    """Serve static local assets and fixed JSON commands behind a per-session capability."""
    assets = files("erasemap").joinpath(asset_directory)
    token = secrets.token_urlsafe(32)
    authorization = f"Bearer {token}".encode("ascii")

    class DashboardHandler(BaseHTTPRequestHandler):
        timeout = 5

        def log_message(self, format: str, *args: object) -> None:
            # Request lines, header parsing errors, and socket failures may contain input.
            pass

        def send_error(
            self, code: int, message: str | None = None, explain: str | None = None
        ) -> None:
            status = HTTPStatus(code)
            if status == HTTPStatus.NOT_IMPLEMENTED:
                status = HTTPStatus.METHOD_NOT_ALLOWED
            self._error(status, status.phrase)

        def _response(self, status: HTTPStatus, mime_type: str, body: bytes) -> None:
            self.close_connection = True
            with suppress(BrokenPipeError, ConnectionResetError):
                self.send_response(status)
                self.send_header("Content-Type", mime_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.send_header("Cache-Control", "no-store")
                policy = _CONTENT_SECURITY_POLICY
                if wasm_worker and self.command == "GET" and self.path == wasm_worker:
                    policy = policy.replace(
                        "script-src 'self'", "script-src 'self' 'wasm-unsafe-eval'"
                    )
                elif wasm_worker:
                    policy += "; worker-src 'self'"
                self.send_header("Content-Security-Policy", policy)
                self.send_header("Cross-Origin-Resource-Policy", "same-origin")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("X-Content-Type-Options", "nosniff")
                if status == HTTPStatus.UNAUTHORIZED:
                    self.send_header("WWW-Authenticate", "Bearer")
                if status == HTTPStatus.METHOD_NOT_ALLOWED:
                    self.send_header("Allow", "GET, POST")
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

        def _json(self, status: HTTPStatus, result: dict[str, object]) -> None:
            body = json.dumps(result).encode("utf-8")
            self._response(status, "application/json; charset=utf-8", body)

        def _error(self, status: HTTPStatus, message: str) -> None:
            self._json(status, {"error": message})

        def _local_request(self) -> bool:
            origins = self.headers.get_all("Origin")
            if self.headers.get_all("Host") != [host] or (
                origins is not None and origins != [origin]
            ):
                self._error(HTTPStatus.FORBIDDEN, "Use the local dashboard URL.")
                return False
            return True

        def _request_target(self) -> str:
            # BaseHTTPRequestHandler may normalize a request target beginning with //.
            return self.requestline.split()[1]

        def do_GET(self) -> None:
            if not self._local_request():
                return
            asset = static_routes.get(self._request_target())
            if asset is None:
                self._error(HTTPStatus.NOT_FOUND, "Dashboard page not found.")
                return
            name, mime_type = asset
            try:
                body = assets.joinpath(name).read_bytes()
                if name.endswith(".gz"):
                    body = gzip.decompress(body)
            except OSError:
                self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "Dashboard asset unavailable.")
                return
            self._response(HTTPStatus.OK, mime_type, body)

        def _read_length(self, maximum: int) -> int | None:
            lengths = self.headers.get_all("Content-Length") or []
            if (
                self.headers.get_all("Transfer-Encoding") is not None
                or len(lengths) != 1
                or not lengths[0].isascii()
                or not lengths[0].isdecimal()
            ):
                self._error(HTTPStatus.BAD_REQUEST, "A valid Content-Length is required.")
                return None
            length_text = lengths[0].lstrip("0") or "0"
            if len(length_text) > len(str(maximum)) or int(length_text) > maximum:
                self._error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Request body is too large.")
                return None
            return int(length_text)

        def _read_arguments(self, maximum: int, *fields: str) -> dict[str, str] | None:
            types = self.headers.get_all("Content-Type") or []
            if len(types) != 1 or types[0].lower() not in {
                "application/json",
                "application/json; charset=utf-8",
            }:
                self._error(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Use application/json.")
                return None

            length = self._read_length(maximum)
            if length is None:
                return None
            try:
                body = self.rfile.read(length)
                if len(body) != length:
                    raise ValueError
                # Preserve object pairs so duplicate keys and arrays cannot pass validation.
                value: object = json.loads(body.decode("utf-8"), object_pairs_hook=tuple)
            except TimeoutError:
                self._error(HTTPStatus.REQUEST_TIMEOUT, "The request body timed out.")
                return None
            except (ValueError, RecursionError):
                value = None
            if isinstance(value, tuple) and len(value) == len(fields):
                arguments = dict(value)
                if arguments.keys() == set(fields) and all(
                    isinstance(argument, str) for argument in arguments.values()
                ):
                    return arguments
            self._error(HTTPStatus.BAD_REQUEST, f"Expected string fields: {', '.join(fields)}.")
            return None

        def _upload_snapshot(self, *, sqlite: bool = False, joint: bool = False) -> None:
            if self.headers.get_all("Content-Type") != ["application/octet-stream"]:
                self._error(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Use application/octet-stream.")
                return
            ids = self.headers.get_all("X-EraSeMap-Subject") or []
            if len(ids) != 1 or not 1 <= len(ids[0]) <= 128 or not ids[0].isascii():
                self._error(HTTPStatus.BAD_REQUEST, "Invalid subject header.")
                return
            store = ""
            if joint:
                versions = self.headers.get_all("X-EraSeMap-Checkpoint") or []
                revisions = self.headers.get_all("X-EraSeMap-Revision") or []
                if any(
                    len(values) != 1 or not 1 <= len(values[0]) <= 120 or not values[0].isascii()
                    for values in (versions, revisions)
                ):
                    self._error(HTTPStatus.BAD_REQUEST, "Invalid checkpoint or revision.")
                    return
            if sqlite:
                stores = self.headers.get_all("X-EraSeMap-Store") or []
                if len(stores) != 1 or not 1 <= len(stores[0]) <= 128 or not stores[0].isascii():
                    self._error(HTTPStatus.BAD_REQUEST, "Invalid SQLite storage header.")
                    return
                store = stores[0]
            length = self._read_length(256 * 1024**2 if sqlite else 2 * 1024**3)
            if length is None:
                return
            if length == 0:
                self._error(HTTPStatus.BAD_REQUEST, "The snapshot is empty.")
                return
            try:
                with TemporaryFile() as snapshot:
                    remaining = length
                    while remaining:
                        chunk = self.rfile.read(min(remaining, 1024 * 1024))
                        if not chunk:
                            self._error(HTTPStatus.BAD_REQUEST, "The snapshot is incomplete.")
                            return
                        snapshot.write(chunk)
                        remaining -= len(chunk)
                    snapshot.seek(0)
                    if sqlite:
                        assert sqlite_upload is not None
                        result = sqlite_upload(ids[0], store, snapshot)
                    elif joint:
                        assert joint_upload is not None
                        result = joint_upload(ids[0], versions[0], revisions[0], snapshot, length)
                    else:
                        assert snapshot_upload is not None
                        result = snapshot_upload(ids[0], snapshot, length)
            except TimeoutError:
                self._error(HTTPStatus.REQUEST_TIMEOUT, "The snapshot upload timed out.")
            except Exception as error:
                mapped = error_handler(error) if error_handler else None
                self._error(*(mapped or (HTTPStatus.INTERNAL_SERVER_ERROR, _WORKSPACE_FAILURE)))
            else:
                self._json(HTTPStatus.OK, result)

        def do_POST(self) -> None:
            if not self._local_request():
                return
            credentials = self.headers.get_all("Authorization") or []
            if len(credentials) != 1 or not compare_digest(
                credentials[0].encode("latin-1"), authorization
            ):
                self._error(HTTPStatus.UNAUTHORIZED, "Open the current dashboard session URL.")
                return
            target = self._request_target()
            route = routes.get(target)
            upload = target == "/api/audit-restore-qdrant" and snapshot_upload is not None
            joint = target == "/api/audit-restore-both" and joint_upload is not None
            sqlite = target == "/api/sqlite-copy" and sqlite_upload is not None
            if (upload or joint or sqlite or target in origin_required) and self.headers.get_all(
                "Origin"
            ) != [origin]:
                self._error(HTTPStatus.FORBIDDEN, "Use the local dashboard URL.")
                return
            if upload or joint or sqlite:
                self._upload_snapshot(sqlite=sqlite, joint=joint)
                return
            if route is None:
                self._error(HTTPStatus.NOT_FOUND, "Dashboard operation not found.")
                return
            fields = route
            arguments = self._read_arguments(
                (body_limits or {}).get(target, _MAX_BODY_BYTES), *fields
            )
            if arguments is None:
                return
            try:
                result = operate(target, arguments)
            except WorkspaceError as error:
                message = str(error)
                status = _WORKSPACE_ERRORS.get(message)
                if status is None:
                    self._error(HTTPStatus.INTERNAL_SERVER_ERROR, _WORKSPACE_FAILURE)
                else:
                    self._error(status, message)
            except Exception as error:
                mapped = error_handler(error) if error_handler else None
                self._error(*(mapped or (HTTPStatus.INTERNAL_SERVER_ERROR, _WORKSPACE_FAILURE)))
            else:
                self._json(HTTPStatus.OK, result)

    # Bind before publishing the URL so port zero resolves to the chosen ephemeral port.
    server = ThreadingHTTPServer((_LOOPBACK, port), DashboardHandler)
    host = f"{_LOOPBACK}:{server.server_port}"
    origin = f"http://{host}"
    return server, origin, token
