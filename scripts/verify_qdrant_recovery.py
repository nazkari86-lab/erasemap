"""Reproduce Qdrant snapshot recovery through EraSeMap's public browser API."""

from __future__ import annotations

import argparse
import http.client
import json
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from erasemap import __version__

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


@contextmanager
def qdrant_container() -> Iterator[str]:
    name = f"erasemap-verify-{uuid4().hex}"
    _docker("run", "--pull", "never", "--rm", "-d", "--name", name, "-p", "127.0.0.1::6333", IMAGE)
    try:
        published = _docker("port", name, "6333/tcp")
        host, _, port = published.rpartition(":")
        if host != "127.0.0.1" or not port.isdecimal():
            raise RuntimeError("Expected one loopback port for the test container.")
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
    finally:
        _docker("stop", name)


@contextmanager
def dashboard() -> Iterator[tuple[str, dict[str, str]]]:
    with TemporaryDirectory(prefix="erasemap-qdrant-verify-") as temp:
        with subprocess.Popen(
            [sys.executable, "-m", "erasemap.cli", "live", "dashboard"],
            stdout=subprocess.PIPE,
            text=True,
            cwd=temp,
        ) as proc:
            try:
                assert proc.stdout is not None
                parsed = urlsplit(proc.stdout.readline().strip())
                if parsed.scheme != "http" or parsed.hostname != "127.0.0.1":
                    raise RuntimeError("Could not start a local EraSeMap dashboard.")
                origin = f"{parsed.scheme}://{parsed.netloc}"
                token = parse_qs(parsed.fragment)["token"][0]
                yield origin, {"Origin": origin, "Authorization": f"Bearer {token}"}
            finally:
                proc.terminate()
                proc.wait(timeout=8)


def seed(address: str) -> bytes:
    collection = f"/collections/{COLLECTION}"
    call(address, collection, method="PUT", payload={"vectors": {"size": 2, "distance": "Cosine"}})
    call(
        address,
        collection + "/index?wait=true",
        method="PUT",
        payload={"field_name": "subject_id", "field_schema": "keyword"},
    )
    call(
        address,
        collection + "/points?wait=true",
        method="PUT",
        payload={
            "points": [
                {"id": 1, "vector": [1, 0], "payload": {"subject_id": SUBJECT}},
                {"id": 2, "vector": [0.9, 0.1], "payload": {"subject_id": SUBJECT}},
                {"id": 3, "vector": [0, 1], "payload": {"subject_id": CONTROL}},
            ]
        },
    )
    snapshot = call(address, collection + "/snapshots?wait=true", method="POST")["result"]["name"]
    if "/" in snapshot or not snapshot.endswith(".snapshot"):
        raise RuntimeError("Qdrant did not return a collection snapshot name.")
    blob = call(address, collection + "/snapshots/" + snapshot)
    if not isinstance(blob, bytes) or not blob:
        raise RuntimeError("Qdrant did not return snapshot bytes.")
    return blob


def search(address: str, collection: str) -> list[int]:
    result = call(
        address,
        f"/collections/{collection}/points/query",
        method="POST",
        payload={"query": [1, 0], "limit": 3, "params": {"exact": True}},
    )
    return [point["id"] for point in result["result"]["points"]]


def verify() -> dict[str, Any]:
    cases = []
    with qdrant_container() as qdrant, dashboard() as (panel, headers):
        snapshot = seed(qdrant)
        baseline = search(qdrant, COLLECTION)
        version = call(qdrant, "/")["version"]
        call(
            panel,
            "/api/audit-connect-qdrant",
            method="POST",
            headers=headers,
            payload={
                "url": qdrant,
                "key": "",
                "collection": COLLECTION,
                "field": "subject_id",
                "subject_type": "keyword",
                "restored": "",
            },
        )
        upload_headers = {
            **headers,
            "X-EraSeMap-Subject": SUBJECT,
            "Content-Type": "application/octet-stream",
        }
        checked_names = set()
        for name, missing, expected_live in (
            ("partial_delete", 2, [1, 3]),
            ("complete_delete", 1, [3]),
        ):
            call(
                qdrant,
                f"/collections/{COLLECTION}/points/delete?wait=true",
                method="POST",
                payload={"points": [missing]},
            )
            report = call(
                panel,
                "/api/audit-restore-qdrant",
                method="POST",
                payload=snapshot,
                headers=upload_headers,
            )
            copy = report["recovery"]["collection"]
            live_ids, copy_ids = search(qdrant, COLLECTION), search(qdrant, copy)
            expected_returned = [str(point) for point in (1, 2) if point not in expected_live]
            if (
                baseline != [1, 2, 3]
                or live_ids != expected_live
                or copy_ids != baseline
                or report["live"]["count"] != len(expected_live) - 1
                or report["restored"]["count"] != 2
                or not report["live_stable"]
                or not report["returned"]
                or report["reappeared_sample_ids"] != expected_returned
                or not copy.startswith("erasemap_restore_")
                or copy in checked_names
                or report["recovery"]["snapshot_sha256"] != sha256(snapshot).hexdigest()
            ):
                raise RuntimeError(f"{name}: recovery report or direct Qdrant query differs.")
            checked_names.add(copy)
            cases.append(
                {
                    "scenario": name,
                    "live_point_count": report["live"]["count"],
                    "restored_point_count": report["restored"]["count"],
                    "returned_ids": report["reappeared_sample_ids"],
                    "live_search_ids": live_ids,
                    "restored_search_ids": copy_ids,
                    "live_stable": report["live_stable"],
                    "restored_collection": copy,
                }
            )
        call(
            panel,
            "/api/audit-restore-qdrant",
            method="POST",
            payload=snapshot,
            headers={**upload_headers, "Origin": "http://localhost:1"},
            expected=403,
        )
        invalid = call(
            panel,
            "/api/audit-restore-qdrant",
            method="POST",
            payload=b"invalid snapshot",
            headers=upload_headers,
            expected=409,
        )
        if "HTTP " not in invalid["error"] or search(qdrant, COLLECTION) != [3]:
            raise RuntimeError(
                "The invalid snapshot case changed the live state or was not rejected."
            )
        snapshot_sha = sha256(snapshot).hexdigest()
    return {
        "erasemap_version": __version__,
        "qdrant_version": version,
        "image": IMAGE,
        "scope": "local native service with three synthetic vectors and exact search",
        "status": "PASS",
        "snapshot_sha256": snapshot_sha,
        "cases": cases,
        "invalid_snapshot_rejected": True,
        "foreign_origin_rejected": True,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Optional JSON result file")
    args = parser.parse_args()
    report = json.dumps(verify(), indent=2) + "\n"
    if args.output:
        with args.output.open("x", encoding="utf-8") as output:
            output.write(report)
    print(report, end="")


if __name__ == "__main__":
    main()
