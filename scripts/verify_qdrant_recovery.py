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


@contextmanager
def loopback_container(
    image: str, internal_port: int, *command: str, platform: str | None = None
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
        yield int(port)
    finally:
        _docker("stop", name)


@contextmanager
def qdrant_container(image: str = IMAGE, *, platform: str | None = None) -> Iterator[str]:
    with loopback_container(image, 6333, platform=platform) as port:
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


def seed(address: str, *, collection_name: str = COLLECTION, target_count: int = 2) -> bytes:
    points = [
        {"id": 1, "vector": [1, 0], "payload": {"subject_id": SUBJECT}},
        {"id": 2, "vector": [0.9, 0.1], "payload": {"subject_id": SUBJECT}},
        {"id": 3, "vector": [0, 1], "payload": {"subject_id": CONTROL}},
        *[
            {"id": point, "vector": [0.1, 0.9], "payload": {"subject_id": SUBJECT}}
            for point in range(4, target_count + 2)
        ],
    ]
    return _seed_points(address, collection_name, points)


def _seed_points(address: str, collection_name: str, points: list[dict[str, Any]]) -> bytes:
    collection = f"/collections/{collection_name}"
    call(address, collection, method="PUT", payload={"vectors": {"size": 2, "distance": "Cosine"}})
    call(
        address,
        collection + "/index?wait=true",
        method="PUT",
        payload={"field_name": "subject_id", "field_schema": "keyword"},
    )
    call(address, collection + "/points?wait=true", method="PUT", payload={"points": points})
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


def verify_paginated(qdrant: str, panel: str, headers: dict[str, str]) -> dict[str, Any]:
    collection = "erasemap_verification_paged"
    count, missing = 520, 500
    snapshot = seed(qdrant, collection_name=collection, target_count=count)
    call(
        qdrant,
        f"/collections/{collection}/points/delete?wait=true",
        method="POST",
        payload={"points": [missing]},
    )
    call(
        panel,
        "/api/audit-connect-qdrant",
        method="POST",
        headers=headers,
        payload={
            "url": qdrant,
            "key": "",
            "collection": collection,
            "field": "subject_id",
            "subject_type": "keyword",
            "restored": "",
        },
    )
    report = call(
        panel,
        "/api/audit-restore-qdrant",
        method="POST",
        payload=snapshot,
        headers={
            **headers,
            "X-EraSeMap-Subject": SUBJECT,
            "Content-Type": "application/octet-stream",
        },
    )
    copy = report["recovery"]["collection"]
    requested_ids = list(range(1, count + 2))
    exact = []
    for name in (collection, copy):
        response = call(
            qdrant,
            f"/collections/{name}/points",
            method="POST",
            payload={
                "ids": requested_ids,
                "with_payload": False,
                "with_vector": False,
            },
        )
        exact.append({point["id"] for point in response["result"]})
    if (
        exact != [set(requested_ids) - {missing}, set(requested_ids)]
        or not report["live_stable"]
        or not report["comparison_complete"]
        or report["live"]["ids_checked"] != count - 1
        or report["restored"]["ids_checked"] != count
        or report["returned_count"] != 1
        or report["shared_count"] != count - 1
        or report["live_only_count"] != 0
        or report["reappeared_sample_ids"] != [str(missing)]
        or str(missing) in report["restored"]["ids"]
        or report["recovery"]["snapshot_sha256"] != sha256(snapshot).hexdigest()
    ):
        raise RuntimeError("Paginated recovery or direct retrieval did not match the evidence.")
    return {
        "live_checked": report["live"]["ids_checked"],
        "restored_checked": report["restored"]["ids_checked"],
        "returned_ids": report["reappeared_sample_ids"],
        "snapshot_sha256": report["recovery"]["snapshot_sha256"],
        "comparison_complete": True,
    }


def verify_same_ids(qdrant: str, panel: str, headers: dict[str, str]) -> dict[str, Any]:
    collection = "erasemap_verification_same_ids"
    sentinel = "synthetic-private-label-"

    def point(ident: int, vector: list[float], label: str, owner: str = SUBJECT) -> dict[str, Any]:
        return {
            "id": ident,
            "vector": vector,
            "payload": {"subject_id": owner, "label": sentinel + label},
        }

    original = [
        point(11, [1.0, 0.0], "vector"),
        point(12, [-1.0, 0.0], "unchanged"),
        point(13, [0.0, -1.0], "snapshot"),
        point(14, [0.0, 1.0], "other", CONTROL),
    ]
    snapshot = _seed_points(qdrant, collection, original)
    live = original.copy()
    live[0] = point(11, [0.0, 1.0], "vector")
    live[2] = point(13, [0.0, -1.0], "live")
    call(
        qdrant,
        f"/collections/{collection}/points?wait=true",
        method="PUT",
        payload={"points": [live[0], live[2]]},
    )
    call(
        panel,
        "/api/audit-connect-qdrant-content",
        method="POST",
        headers=headers,
        payload={
            "url": qdrant,
            "key": "",
            "collection": collection,
            "field": "subject_id",
            "subject_type": "keyword",
            "restored": "",
            "vectors": "yes",
            "fields": "label",
        },
    )
    report = call(
        panel,
        "/api/audit-restore-qdrant",
        method="POST",
        payload=snapshot,
        headers={
            **headers,
            "X-EraSeMap-Subject": SUBJECT,
            "Content-Type": "application/octet-stream",
        },
    )
    copy = report["recovery"]["collection"]
    for name, expected_points in ((collection, live), (copy, original)):
        result = call(
            qdrant,
            f"/collections/{name}/points/scroll",
            method="POST",
            payload={"limit": len(original) + 1, "with_payload": True, "with_vector": True},
        )["result"]
        actual = [
            {key: row[key] for key in ("id", "vector", "payload")} for row in result["points"]
        ]
        if actual != expected_points or result.get("next_page_offset") is not None:
            raise RuntimeError("Same-ID recovery differs from the expected Qdrant points.")

    # Compare the same two collections with the default ID-only observation.
    call(
        panel,
        "/api/audit-connect-qdrant",
        method="POST",
        headers=headers,
        payload={
            "url": qdrant,
            "key": "",
            "collection": collection,
            "field": "subject_id",
            "subject_type": "keyword",
            "restored": copy,
        },
    )
    baseline = call(
        panel, "/api/audit-qdrant", method="POST", headers=headers, payload={"subject": SUBJECT}
    )
    if (
        baseline["assessment"]["status"] != "RETURN_NOT_DETECTED"
        or baseline["shared_count"] != 3
        or baseline["returned_count"] != 0
        or baseline["live_only_count"] != 0
        or "content_comparison" in baseline
        or "content_requested" in baseline
    ):
        raise RuntimeError("ID-only comparison gave unexpected results on the same collections.")

    vectors = [row["vector"] for row in original + live]

    def contains_vector(value: Any) -> bool:
        if isinstance(value, dict):
            return any(contains_vector(item) for item in value.values())
        if isinstance(value, list):
            return value in vectors or any(contains_vector(item) for item in value)
        return False

    if sentinel in json.dumps(report) or contains_vector(report):
        raise RuntimeError("Same-ID recovery exposed a private label or vector.")

    expected = {
        "complete": True,
        "checked_count": 3,
        "changed_count": 2,
        "vector_changed_count": 1,
        "fields": {"label": 1},
        "sample_ids": ["11", "13"],
        "samples": [
            {"id": "11", "vector": True, "fields": []},
            {"id": "13", "vector": False, "fields": ["label"]},
        ],
    }
    comparison = {key: report["content_comparison"][key] for key in expected}
    if (
        comparison != expected
        or comparison["complete"] is not True
        or report["assessment"]["status"] != "CONTENT_CHANGED"
        or report["returned_count"] != 0
        or report["live_stable"] is not True
        or report["shared_count"] != 3
        or report["live_only_count"] != 0
        or not copy.startswith("erasemap_restore_")
        or report["recovery"]["snapshot_sha256"] != sha256(snapshot).hexdigest()
    ):
        raise RuntimeError("Same-ID recovery report does not match the native snapshot.")
    return {
        "id_only": {
            "status": baseline["assessment"]["status"],
            "shared_count": baseline["shared_count"],
            "returned_count": baseline["returned_count"],
        },
        "content_comparison": comparison,
        "live_point_count": report["live"]["count"],
        "restored_point_count": report["restored"]["count"],
        "unchanged_ids": sorted(set(report["live"]["ids"]) - set(comparison["sample_ids"])),
        "status": report["assessment"]["status"],
        "returned_count": report["returned_count"],
        "live_stable": report["live_stable"],
        "snapshot_sha256": report["recovery"]["snapshot_sha256"],
    }


def verify(image: str = IMAGE, *, platform: str | None = None) -> dict[str, Any]:
    cases = []
    with qdrant_container(image, platform=platform) as qdrant, dashboard() as (panel, headers):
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
                or report["shared_count"] != len(expected_live) - 1
                or report["live_only_count"] != 0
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
                    "shared_point_count": report["shared_count"],
                    "live_only_point_count": report["live_only_count"],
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
        paginated = verify_paginated(qdrant, panel, headers)
        same_ids = verify_same_ids(qdrant, panel, headers)
    return {
        "erasemap_version": __version__,
        "qdrant_version": version,
        "image": image,
        "scope": "local native service with synthetic vectors",
        "status": "PASS",
        "snapshot_sha256": snapshot_sha,
        "cases": cases,
        "paginated": paginated,
        "same_ids": same_ids,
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
