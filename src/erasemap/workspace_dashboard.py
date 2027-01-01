"""A loopback-only browser interface to one local erasure workspace."""

from __future__ import annotations

import json
import secrets
from collections.abc import Callable
from contextlib import suppress
from hmac import compare_digest
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from tempfile import TemporaryFile
from typing import BinaryIO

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
_WORKSPACE_FAILURE = "The local workspace could not complete this operation."


def serve_dashboard(
    port: int,
    asset_directory: str,
    static_routes: dict[str, tuple[str, str]],
    routes: dict[str, tuple[str, ...]],
    operate: Callable[[str, dict[str, str]], dict[str, object]],
    *,
    origin_required: frozenset[str] = frozenset(),
    error_handler: Callable[[Exception], tuple[HTTPStatus, str] | None] | None = None,
    body_limits: dict[str, int] | None = None,
    snapshot_upload: Callable[[str, BinaryIO, int], dict[str, object]] | None = None,
    joint_upload: Callable[[str, str, str, BinaryIO, int], dict[str, object]] | None = None,
    report_upload: Callable | None = None,
    rehearsal_upload: Callable[[str, str, BinaryIO], dict[str, object]] | None = None,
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
            overview = self._request_target() == "/api/summary-copy"
            if overview:
                revisions = self.headers.get_all("X-EraSeMap-Revision") or []
                if len(revisions) != 1:
                    self._error(HTTPStatus.BAD_REQUEST, "Expected one revision.")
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
                    if overview:
                        assert report_upload is not None
                        result = report_upload(ids[0], store, revisions[0], snapshot)
                    elif sqlite and self._request_target() == "/api/sqlite-trial":
                        assert rehearsal_upload is not None
                        result = rehearsal_upload(ids[0], store, snapshot)
                    elif sqlite:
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
            sqlite = (target == "/api/sqlite-copy" and sqlite_upload is not None) or (
                target == "/api/summary-copy" and report_upload is not None
            ) or (target == "/api/sqlite-trial" and rehearsal_upload is not None)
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
