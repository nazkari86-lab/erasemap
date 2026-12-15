"""Provision an isolated, pinned Qdrant on loopback for reproducible measurements."""

from __future__ import annotations

import http.client
import json
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from time import monotonic, sleep
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

IMAGE = "qdrant/qdrant@sha256:6ac4807063bbecddca0250bfbcff52acf18c22263b904d12919349e6d0a408f1"
SUBJECT = "sample-verification"
CONTROL = "control-verification"
COLLECTION = "erasemap_verification_live"


def _docker(*arguments: str) -> str:
    return subprocess.check_output(
        ["docker", *arguments],
        text=True,
        timeout=60,
    ).strip()


def call(
    address: str,
    route: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | bytes | None = None,
    headers: dict[str, str] | None = None,
    expected: int = 200,
) -> Any:
    parts = urlsplit(address)
    if parts.hostname is None:
        raise ValueError("Expected a Qdrant or dashboard URL with a host.")
    connection = http.client.HTTPConnection(parts.hostname, parts.port, timeout=35)
    try:
        wire_headers = dict(headers or {})
        wire_body: bytes | None
        if isinstance(payload, dict):
            wire_headers["Content-Type"] = "application/json"
            wire_body = json.dumps(payload, allow_nan=False).encode()
        else:
            wire_body = payload
        connection.request(method, route, body=wire_body, headers=wire_headers)
        response = connection.getresponse()
        body = response.read(4 * 1024 * 1024 + 1)
        if response.status != expected or len(body) > 4 * 1024 * 1024:
            raise RuntimeError(f"{method} {route} returned HTTP {response.status}.")
        return (
            json.loads(body) if response.headers.get_content_type() == "application/json" else body
        )
    finally:
        connection.close()


def _wait_removed(name: str) -> None:
    # Docker may acknowledge stop before asynchronous --rm is observable.
    deadline = monotonic() + 10
    while _docker("ps", "-aq", "--filter", f"name=^/{name}$"):
        if monotonic() >= deadline:
            raise RuntimeError(f"Test container still registered after stop: {name}")
        sleep(0.1)


@contextmanager
def loopback_container(
    image: str, internal_port: int, *command: str, platform: str | None = None, identity=None
) -> Iterator[int]:
    name = f"erasemap-verify-{uuid4().hex}"
    platform_options = ("--platform", platform) if platform is not None else ()
    _docker(
        "run",
        "--pull",
        "never",
        "--rm",
        "-d",
        "--name",
        name,
        *platform_options,
        "-p",
        f"127.0.0.1::{internal_port}",
        image,
        *command,
    )
    try:
        published = _docker("port", name, f"{internal_port}/tcp")
        host, _, port = published.rpartition(":")
        if host != "127.0.0.1" or not port.isdecimal():
            raise RuntimeError("Expected one loopback port for the test container.")
        if identity is not None:
            identity.append(name)
        yield int(port)
    finally:
        _docker("stop", name)
        _wait_removed(name)


@contextmanager
def qdrant_container(
    image: str = IMAGE, *, platform: str | None = None, identity=None
) -> Iterator[str]:
    with loopback_container(image, 6333, platform=platform, identity=identity) as port:
        address = f"http://127.0.0.1:{port}"
        deadline = monotonic() + 20
        while monotonic() < deadline:
            try:
                call(address, "/readyz")
                break
            except (OSError, RuntimeError):
                sleep(0.1)
        else:
            raise RuntimeError("Qdrant did not become ready.")
        yield address
