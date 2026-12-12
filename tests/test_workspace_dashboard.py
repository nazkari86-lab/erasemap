from __future__ import annotations

import io
import json
import shlex
import sys
from collections.abc import Iterator
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread
from typing import Any
from urllib.parse import urlsplit

import pytest

from erasemap.cli import main
from erasemap.workspace import LocalErasureWorkspace
from erasemap.workspace_dashboard import dashboard_session

_TARGET = "test-subject"
_RETAINED = "test-retained"
_PAYLOAD = "private synthetic record value"


class _TerminalInput(io.StringIO):
    def isatty(self) -> bool:
        return True


class _DashboardClient:
    def __init__(self, url: str) -> None:
        parsed = urlsplit(url)
        assert parsed.scheme == "http"
        assert parsed.hostname == "127.0.0.1" and parsed.port
        assert parsed.path == "/" and not parsed.query
        assert len(parsed.fragment) >= 32
        self.host = parsed.netloc
        self.origin = f"http://{self.host}"
        self.token = parsed.fragment

    def request(
        self,
        method: str,
        path: str,
        body: str | bytes | None = None,
        *,
        authorized: bool = True,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        sent_headers: dict[str, str] = {}
        if authorized:
            sent_headers["Authorization"] = f"Bearer {self.token}"
        if body is not None:
            sent_headers["Content-Type"] = "application/json"
        sent_headers.update(headers or {})
        connection = HTTPConnection(self.host, timeout=5)
        try:
            connection.request(method, path, body, sent_headers)
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()

    def api(self, route: str, *, status: int = 200, **body: str) -> dict[str, Any]:
        code, headers, raw = self.request(
            "POST", f"/api/{route}", json.dumps(body), headers={"Origin": self.origin}
        )
        assert code == status, raw
        assert _PAYLOAD.encode() not in raw
        assert self.token.encode() not in raw
        assert headers["Content-Type"] == "application/json; charset=utf-8"
        value = json.loads(raw)
        assert isinstance(value, dict)
        return value


@pytest.fixture
def local_dashboard(
    tmp_path: Path,
) -> Iterator[tuple[_DashboardClient, LocalErasureWorkspace, Path]]:
    database = tmp_path / "workspace O'Neil; audit.sqlite3"
    workspace = LocalErasureWorkspace.initialize(database)
    workspace.put(_TARGET, "first", _PAYLOAD)
    workspace.put(_RETAINED, "first", "keep me")
    workspace.snapshot()
    server, url = dashboard_session(database)
    assert server.server_address == ("127.0.0.1", urlsplit(url).port)
    with server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
        thread.start()
        try:
            yield _DashboardClient(url), workspace, database
        finally:
            server.shutdown()
            thread.join(timeout=5)
            assert not thread.is_alive()


@pytest.mark.parametrize("port", [-1, 65536])
def test_dashboard_rejects_ports_outside_tcp_range(tmp_path: Path, port: int) -> None:
    with pytest.raises(ValueError, match="port must be between 0 and 65535"):
        dashboard_session(tmp_path / "workspace.sqlite3", port=port)


def test_dashboard_lifecycle_requires_local_terminal_approval(
    local_dashboard: tuple[_DashboardClient, LocalErasureWorkspace, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, workspace, database = local_dashboard
    counts = {"records": 1, "projection": 1, "managed_snapshot": 1}
    assert client.api("inspect", subject_id=_TARGET) == workspace.inspect(_TARGET)
    assert client.api("inspect", subject_id=_TARGET)["counts"] == counts
    pending = client.api("prepare", subject_id=_TARGET)
    plan_id = pending["plan_id"]
    assert pending["state"] == "pending" and pending["counts"] == counts
    command = shlex.split(pending["approval_command"])
    assert command == [
        sys.executable,
        "-m",
        "erasemap.cli",
        "workspace",
        "--db",
        str(database),
        "approve",
        plan_id,
    ]
    assert client.api("status", plan_id=plan_id) == pending
    assert client.api("approve", status=404, plan_id=plan_id) == {
        "error": "Dashboard operation not found."
    }
    assert client.api("execute", status=409, plan_id=plan_id) == {
        "error": "The erasure plan requires approval in the local CLI."
    }
    assert client.api("inspect", subject_id=_TARGET)["counts"] == counts
    assert client.api("verify", plan_id=plan_id)["verdict"] != "COMPLETE_WITHIN_ENVELOPE"

    monkeypatch.setattr(sys, "stdin", _TerminalInput(f"DELETE {_TARGET}\n"))
    assert main(command[3:]) == 0
    assert client.api("status", plan_id=plan_id)["state"] == "approved"
    assert client.api("execute", plan_id=plan_id)["erased_counts"] == counts
    assert workspace.replay() == 1
    proof = client.api("verify", plan_id=plan_id)
    assert proof["state"] == "executed"
    assert proof["tombstone_matches_plan"] is True
    assert proof["replay_eligible"] == 0
    assert proof["counts"] == dict.fromkeys(counts, 0)
    assert proof["verdict"] == "COMPLETE_WITHIN_ENVELOPE"
    assert proof["proof_digest"].startswith("sha256:")
    assert client.api("inspect", subject_id=_RETAINED)["counts"] == counts


@pytest.mark.parametrize(
    ("headers", "authorized", "status"),
    [
        ({}, False, 401),
        ({"Authorization": "Bearer incorrect"}, True, 401),
        ({"Origin": "null"}, True, 403),
        ({"Origin": "https://example.invalid"}, True, 403),
        ({"Host": "example.invalid"}, True, 403),
    ],
)
def test_dashboard_refuses_nonlocal_and_unauthorized_operations_before_body(
    local_dashboard: tuple[_DashboardClient, LocalErasureWorkspace, Path],
    capsys: pytest.CaptureFixture[str],
    headers: dict[str, str],
    authorized: bool,
    status: int,
) -> None:
    client, workspace, _ = local_dashboard
    code, received, raw = client.request(
        "POST",
        "/api/prepare",
        "sensitive malformed body",
        authorized=authorized,
        headers={"Content-Type": "text/plain", "Content-Length": "99999", **headers},
    )
    assert code == status
    assert "Access-Control-Allow-Origin" not in received
    assert list(json.loads(raw)) == ["error"]
    assert not workspace.inspect(_TARGET)["tombstone_present"]
    output = capsys.readouterr()
    assert (output.out, output.err) == ("", "")


@pytest.mark.parametrize(
    ("body", "headers", "status"),
    [
        ('{"subject_id":"test-subject","subject_id":"other"}', {}, 400),
        ('{"subject_id":"test-subject","file":"workspace.sqlite3"}', {}, 400),
        ('[["subject_id","test-subject"]]', {}, 400),
        ('{"subject_id":null}', {}, 400),
        ('{"subject_id":"test-subject"', {}, 400),
        (b'{"subject_id":"\xff"}', {}, 400),
        ('{"subject_id":"test-subject"}', {"Transfer-Encoding": "chunked"}, 400),
        ('{"subject_id":"test-subject"}', {"Content-Type": "text/plain"}, 415),
        (" " * 2049, {}, 413),
    ],
)
def test_dashboard_rejects_invalid_request_bodies(
    local_dashboard: tuple[_DashboardClient, LocalErasureWorkspace, Path],
    body: str | bytes,
    headers: dict[str, str],
    status: int,
) -> None:
    client, _, _ = local_dashboard
    code, _, raw = client.request("POST", "/api/prepare", body, headers=headers)
    assert code == status
    assert list(json.loads(raw)) == ["error"]


def test_dashboard_static_routes_stay_local_and_do_not_leak_session_data(
    local_dashboard: tuple[_DashboardClient, LocalErasureWorkspace, Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    client, _, database = local_dashboard
    for route, mime_type in {
        "/": "text/html",
        "/app.js": "text/javascript",
        "/app.css": "text/css",
    }.items():
        code, headers, body = client.request("GET", route, authorized=False)
        assert code == 200 and body
        assert headers["Content-Type"] == f"{mime_type}; charset=utf-8"
        assert headers["Cache-Control"] == "no-store"
        assert headers["Referrer-Policy"] == "no-referrer"
        assert headers["X-Content-Type-Options"] == "nosniff"
        assert headers["Cross-Origin-Resource-Policy"] == "same-origin"
        assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]
        for sensitive in (client.token, str(database), _PAYLOAD):
            assert sensitive.encode() not in body
    for route in ("/api/inspect", "/index.html", "/../workspace.py", "//", "/?x=1"):
        assert client.request("GET", route)[0] == 404
    assert client.request("GET", "/", headers={"Origin": "https://example.invalid"})[0] == 403
    status, headers, _ = client.request("OPTIONS", "/api/execute")
    assert status == 405 and "Access-Control-Allow-Origin" not in headers
    output = capsys.readouterr()
    assert (output.out, output.err) == ("", "")


def test_dashboard_archive_result_requires_records_from_selected_plan(tmp_path: Path) -> None:
    import hashlib

    live = tmp_path / "live.sqlite"
    old = tmp_path / "old.sqlite"
    inventory = tmp_path / "inventory.json"
    workspace = LocalErasureWorkspace.initialize(live)
    for subject in ("earlier", "retained"):
        workspace.put(subject, "invoice-1", subject)
    workspace.snapshot()
    workspace.backup(old)
    workspace.put("later", "invoice-2", "created after the archive")

    plans = {}
    for subject in ("earlier", "later"):
        plan = workspace.prepare(subject)
        plan_id = str(plan["plan_id"])
        workspace.execute(plan_id, confirmed_digest=str(plan["plan_digest"]))
        plans[subject] = plan_id

    inventory.write_text(
        json.dumps(
            {
                "backups": [
                    {
                        "id": "old",
                        "path": old.name,
                        "sha256": hashlib.sha256(old.read_bytes()).hexdigest(),
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    server, url = dashboard_session(live, rehearsal_backup=old, archive_inventory=inventory)
    parsed = urlsplit(url)
    client = _DashboardClient(url)
    assert parsed.fragment.startswith("token=")
    client.token = parsed.fragment.split("&", 1)[0].removeprefix("token=")
    with server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
        thread.start()
        try:
            previous = client.api("rehearse", plan_id=plans["earlier"])
            assert previous["verdict"] == "PASS"
            assert previous["selected_plan"]["stores"]["records"]["unguarded_target_rows"] == 1
            current = client.api("rehearse", plan_id=plans["later"])
            assert current["unguarded_exposed_subjects"] == 1
            assert current["verdict"] == "INCONCLUSIVE"
            assert current["selected_plan"]["exercised"] is False
            complete = client.api("check-archives", plan_id=plans["earlier"])
            assert complete["verdict"] == "PASS"
            unknown = client.api("check-archives", plan_id=plans["later"])
            assert unknown["verdict"] == "UNVERIFIED"
            assert unknown["verified_backups"] == 0
            assert unknown["backups"][0]["reason"] == "selected_plan_not_exercised"
        finally:
            server.shutdown()
            thread.join(timeout=5)
