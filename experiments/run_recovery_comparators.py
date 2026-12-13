"""Compare exact current-state and inventory-aware audits on local test data."""

from __future__ import annotations

import argparse
import json
import sqlite3
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from time import sleep
from typing import Any, cast

import redis

from erasemap import __version__
from erasemap.open_transfer import ControlCandidate, PhysicalOutcome, decide_physical_outcome
from scripts.verify_qdrant_recovery import (
    IMAGE,
    call,
    dashboard,
    loopback_container,
    qdrant_container,
)

SCENARIOS = {
    "clean_copy": "COMPLETE",
    "old_copy": "INCOMPLETE",
    "working_derivative": "INCOMPLETE",
    "missing_copy": "UNVERIFIED",
}
SUBJECT = "experiment-1"
CONTROL = "preserved-value"
REDIS_IMAGE = "redis@sha256:9d317178eceac8454a2284a9e6df2466b93c745529947f0cd42a0fa9609d7005"
CONTROLS = (
    ControlCandidate("clear-working-derivative", 1, frozenset({"derivative"})),
    ControlCandidate("filter-during-restore", 1, frozenset({"recovery"})),
)


@dataclass(frozen=True)
class Observed:
    primary_present: bool
    derivative_present: bool
    restored_present: bool | None
    control_preserved: bool


def sqlite_case(root: Path, scenario: str) -> Observed:
    with closing(sqlite3.connect(root / "working.sqlite")) as live:
        live.execute("CREATE TABLE records (id TEXT PRIMARY KEY, data TEXT)")
        live.executemany(
            "INSERT INTO records VALUES (?, ?)",
            [("primary", SUBJECT), ("control", CONTROL)],
        )
        live.commit()

        def backup() -> None:
            with closing(sqlite3.connect(root / "copy.sqlite")) as copy:
                live.backup(copy)

        if scenario == "old_copy":
            backup()
        live.execute("DELETE FROM records WHERE id='primary'")
        live.commit()
        if scenario in {"clean_copy", "working_derivative"}:
            backup()
        if scenario == "working_derivative":
            live.execute("INSERT INTO records VALUES (?, ?)", ("derived", SUBJECT))
            live.commit()
        current = dict(live.execute("SELECT id, data FROM records"))
        retained = current.get("control") == CONTROL
        if scenario == "missing_copy":
            return Observed("primary" in current, "derived" in current, None, retained)
        with closing(sqlite3.connect(root / "copy.sqlite")) as copy:
            restored = dict(copy.execute("SELECT id, data FROM records"))
            return Observed(
                "primary" in current,
                current.get("derived") == SUBJECT,
                SUBJECT in restored.values(),
                retained and restored.get("control") == CONTROL,
            )


@contextmanager
def redis_container(image: str, platform: str | None) -> Iterator[redis.Redis]:
    with (
        loopback_container(
            image, 6379, "redis-server", "--save", "", "--appendonly", "no", platform=platform
        ) as port,
        redis.Redis(host="127.0.0.1", port=port, socket_timeout=2) as client,
    ):
        for _ in range(100):
            try:
                client.ping()
                break
            except redis.ConnectionError:
                sleep(0.05)
        else:
            raise RuntimeError("Redis did not start")
        yield client


@contextmanager
def redis_server(root: Path) -> Iterator[redis.Redis]:
    socket = root / "redis.sock"
    with (
        subprocess.Popen(
            [
                "redis-server",
                "--port",
                "0",
                "--unixsocket",
                str(socket),
                "--unixsocketperm",
                "700",
                "--save",
                "",
                "--appendonly",
                "no",
                "--dir",
                str(root),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.STDOUT,
        ) as process,
        redis.Redis(unix_socket_path=str(socket), socket_timeout=2) as client,
    ):
        try:
            for _ in range(100):
                if process.poll() is not None:
                    raise RuntimeError("Redis exited before the experiment")
                try:
                    client.ping()
                    break
                except redis.ConnectionError:
                    sleep(0.05)
            else:
                raise RuntimeError("Redis did not start")
            yield client
        finally:
            process.terminate()
            process.wait(timeout=5)


def redis_case(client: redis.Redis, scenario: str) -> Observed:
    primary, derivative, control, restored, restored_control = (
        f"{scenario}:{name}" for name in ("primary", "derived", "control", "copy", "copy-control")
    )
    client.set(primary, SUBJECT)
    client.set(control, CONTROL)
    control_dump = cast(bytes | None, client.dump(control))
    snapshot = cast(bytes | None, client.dump(primary)) if scenario == "old_copy" else None
    client.delete(primary)
    if scenario == "working_derivative":
        client.set(derivative, SUBJECT)
    current = cast(list[bytes | None], client.mget(primary, derivative, control))
    if scenario == "missing_copy":
        return Observed(
            current[0] is not None, current[1] is not None, None, current[2] == CONTROL.encode()
        )
    if snapshot is not None:
        client.restore(restored, 0, snapshot)
    if control_dump is None:
        raise RuntimeError("Redis did not serialize the control key")
    client.restore(restored_control, 0, control_dump)
    return Observed(
        current[0] is not None,
        current[1] == SUBJECT.encode(),
        client.get(restored) == SUBJECT.encode(),
        current[2] == client.get(restored_control) == CONTROL.encode(),
    )


def qdrant_case(server: str, panel: str, headers: dict[str, str], scenario: str) -> Observed:
    name = f"compare_{scenario}"
    route = f"/collections/{name}"
    call(server, route, method="PUT", payload={"vectors": {"size": 2, "distance": "Cosine"}})
    call(
        server,
        route + "/index?wait=true",
        method="PUT",
        payload={"field_name": "subject_id", "field_schema": "keyword"},
    )

    def put(points: dict[int, str]) -> None:
        call(
            server,
            route + "/points?wait=true",
            method="PUT",
            payload={
                "points": [
                    {"id": point, "vector": [1, 0], "payload": {"subject_id": value}}
                    for point, value in points.items()
                ],
            },
        )

    def read(collection: str) -> dict[int, str]:
        body = call(
            server,
            f"/collections/{collection}/points",
            method="POST",
            payload={
                "ids": [1, 2, 3],
                "with_payload": True,
            },
        )
        return {row["id"]: row["payload"]["subject_id"] for row in body["result"]}

    def capture() -> bytes:
        info = call(server, route + "/snapshots?wait=true", method="POST")
        result = call(server, route + "/snapshots/" + info["result"]["name"])
        if not isinstance(result, bytes) or not result:
            raise RuntimeError("Qdrant did not return snapshot bytes")
        return result

    put({1: SUBJECT, 3: CONTROL})
    snapshot = capture() if scenario == "old_copy" else None
    call(server, route + "/points/delete?wait=true", method="POST", payload={"points": [1]})
    if scenario in {"clean_copy", "working_derivative"}:
        snapshot = capture()
    if scenario == "working_derivative":
        put({2: SUBJECT})
    current = read(name)
    retained = current.get(3) == CONTROL
    if scenario == "missing_copy":
        return Observed(1 in current, 2 in current, None, retained)
    if snapshot is None:
        raise RuntimeError("Expected a Qdrant snapshot")
    call(
        panel,
        "/api/audit-connect-qdrant",
        method="POST",
        headers=headers,
        payload={
            "url": server,
            "key": "",
            "collection": name,
            "field": "subject_id",
            "subject_type": "keyword",
            "restored": "",
        },
    )
    comparison = call(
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
    restored = read(comparison["recovery"]["collection"])
    live_ids = {str(point) for point, value in current.items() if value == SUBJECT}
    copy_ids = {str(point) for point, value in restored.items() if value == SUBJECT}
    if (
        not comparison["comparison_complete"]
        or not comparison["live_stable"]
        or set(comparison["reappeared_sample_ids"]) != copy_ids - live_ids
        or read(name) != current
    ):
        raise RuntimeError("Qdrant direct reads and the EraSeMap comparison disagree")
    return Observed(
        current.get(1) == SUBJECT,
        current.get(2) == SUBJECT,
        bool(copy_ids),
        retained and restored.get(3) == CONTROL,
    )


def outcome(family: str, scenario: str, observed: Observed) -> dict[str, Any]:
    expected = SCENARIOS[scenario]
    copy_available = observed.restored_present is not None
    if (
        observed.primary_present
        or not observed.control_preserved
        or observed.derivative_present != (scenario == "working_derivative")
        or observed.restored_present
        != {
            "clean_copy": False,
            "old_copy": True,
            "working_derivative": False,
            "missing_copy": None,
        }[scenario]
    ):
        raise RuntimeError(f"{family}/{scenario}: measurement differs from the scripted scenario")

    # The inventory comparator uses a direct if/else rule over the storage observations.
    inventory = "UNVERIFIED"
    if observed.primary_present or observed.derivative_present or observed.restored_present:
        inventory = "INCOMPLETE"
    elif copy_available:
        inventory = "COMPLETE"

    decision = decide_physical_outcome(
        PhysicalOutcome(
            not observed.primary_present,
            observed.derivative_present,
            observed.restored_present,
            copy_available,
            1,
            int(observed.control_preserved),
        ),
        CONTROLS,
    )
    return {
        "family": family,
        "scenario": scenario,
        "expected": expected,
        "observations": asdict(observed),
        "current_state": "COMPLETE" if decision.typed_complete else "INCOMPLETE",
        "inventory_aware": inventory,
        "erasemap": decision.erasemap_verdict,
        "witness": decision.shortest_witness,
    }


def run(
    *,
    qdrant_image: str = IMAGE,
    redis_image: str | None = None,
    platform: str | None = None,
) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(
        prefix="erasemap-comp-", dir="/tmp" if redis_image is None else None
    ) as tmp:
        root = Path(tmp)
        redis_service = (
            redis_server(root) if redis_image is None else redis_container(redis_image, platform)
        )
        with (
            redis_service as client,
            qdrant_container(qdrant_image, platform=platform) as qdrant,
            dashboard() as (panel, headers),
        ):
            redis_version = cast(dict[str, Any], client.info("server"))["redis_version"]
            qdrant_version = call(qdrant, "/")["version"]
            for scenario in SCENARIOS:
                work = root / scenario
                work.mkdir()
                rows.extend(
                    (
                        outcome("sqlite", scenario, sqlite_case(work, scenario)),
                        outcome("redis", scenario, redis_case(client, scenario)),
                        outcome("qdrant", scenario, qdrant_case(qdrant, panel, headers, scenario)),
                    )
                )

    methods = ("current_state", "inventory_aware", "erasemap")
    totals = {
        method: {
            "correct": sum(row[method] == row["expected"] for row in rows),
            "false_complete_on_return": sum(
                row[method] == "COMPLETE" and row["scenario"] == "old_copy" for row in rows
            ),
            "false_complete_on_missing_copy": sum(
                row[method] == "COMPLETE" and row["scenario"] == "missing_copy" for row in rows
            ),
        }
        for method in methods
    }
    if any(totals[method]["correct"] != len(rows) for method in ("inventory_aware", "erasemap")):
        raise RuntimeError("An inventory-aware method disagrees with the scripted outcome")
    return {
        "schema_version": "erasemap-recovery-comparators-v1",
        "scope": "project-authored local integration; synthetic records",
        "era_semap_version": __version__,
        "service_versions": {
            "qdrant": qdrant_version,
            "redis": redis_version,
            "sqlite": sqlite3.sqlite_version,
        },
        "qdrant_image": qdrant_image,
        **({"redis_image": redis_image} if redis_image is not None else {}),
        "totals": totals,
        "trials": rows,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--docker-redis", action="store_true", help="Use the bundled Redis image")
    parser.add_argument("--qdrant-image", default=IMAGE, help="Local image reference")
    parser.add_argument("--redis-image", default=REDIS_IMAGE, help="Local image reference")
    parser.add_argument("--platform", choices=("linux/arm64", "linux/amd64"))
    parser.add_argument("--expected", type=Path, help="Compare observations and verdicts")
    args = parser.parse_args()
    report = run(
        qdrant_image=args.qdrant_image,
        redis_image=args.redis_image if args.docker_redis else None,
        platform=args.platform,
    )
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2)
        stream.write("\n")
    print(json.dumps(report["totals"], indent=2))
    if args.expected is not None:
        expected = json.loads(args.expected.read_text(encoding="utf-8"))
        observed = json.loads(json.dumps(report))
        for field in ("schema_version", "scope", "trials", "totals"):
            if observed[field] != expected[field]:
                parser.exit(1, f"Новый результат отличается от сохранённого в поле {field}.\n")
        print("Совпали наблюдения и решения во всех 12 испытаниях.")


if __name__ == "__main__":
    main()
