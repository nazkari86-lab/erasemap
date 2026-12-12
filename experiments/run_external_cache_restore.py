"""Replay a window of the public Twitter cache trace on an isolated PostgreSQL cluster."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import shutil
import subprocess
import tempfile
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from itertools import islice
from pathlib import Path
from time import perf_counter

from erasemap.open_transfer import ControlCandidate, PhysicalOutcome, decide_physical_outcome

OPERATIONS = frozenset(
    {"get", "gets", "set", "add", "replace", "cas", "append", "prepend", "delete", "incr", "decr"}
)
OBSERVED_DELETE = "delete"
MAX_PAYLOAD_BYTES = 4096
TRACE_COMMIT = "1c503676d6972d4394a360e09162149a6c00f516"
RESTORE_CANDIDATE = ControlCandidate("filter-restore-and-replay", 1, frozenset({"recovery"}))


@dataclass(frozen=True, slots=True)
class Access:
    key: int
    payload_bytes: int
    ttl: int
    operation: str


@dataclass(frozen=True, slots=True)
class Workload:
    initial: dict[int, Access]
    replay: tuple[Access, ...]
    deleted: frozenset[int]
    replayable_targets: frozenset[int]
    native_final_targets: frozenset[int]
    operation_counts: dict[str, int]
    minimum_timestamp: int
    maximum_timestamp: int
    timestamp_inversions: int
    capped_values: int


def load_workload(trace: Path, *, offset: int, warmup: int, replay: int, targets: int) -> Workload:
    if offset < 0 or min(warmup, replay, targets) <= 0:
        raise ValueError("offset must be nonnegative, and window lengths and targets positive")
    aliases: dict[str, int] = {}
    initial: dict[int, Access] = {}
    later: list[Access] = []
    operations: Counter[str] = Counter()
    minimum_timestamp = maximum_timestamp = previous_timestamp = capped = inversions = 0
    with trace.open(newline="", encoding="utf-8") as source:
        rows = islice(csv.reader(source), offset, offset + warmup + replay)
        for number, row in enumerate(rows):
            timestamp, raw_key, _, size, _, operation, ttl = row
            seconds, size_bytes, ttl_seconds = int(timestamp), int(size), int(ttl)
            if (
                not raw_key
                or operation not in OPERATIONS
                or min(seconds, size_bytes, ttl_seconds) < 0
            ):
                raise ValueError(f"invalid cache trace record at line {offset + number + 1}")
            # Keep the publisher's request order. Adjacent timestamps can move backward.
            minimum_timestamp = min(minimum_timestamp, seconds) if number else seconds
            maximum_timestamp = max(maximum_timestamp, seconds)
            inversions += seconds < previous_timestamp
            previous_timestamp = seconds
            operations[operation] += 1
            capped += size_bytes > MAX_PAYLOAD_BYTES
            key = aliases.setdefault(raw_key, len(aliases) + 1)
            item = Access(key, min(size_bytes, MAX_PAYLOAD_BYTES), ttl_seconds, operation)
            if number >= warmup:
                later.append(item)
            elif operation == OBSERVED_DELETE:
                initial.pop(key, None)
            else:
                initial[key] = item

    if len(later) != replay:
        raise ValueError("trace ends before the requested replay window")
    # A later non-delete access is used as a stale materialization event. The original
    # request log does not contain hit/miss or write outcomes. This is a workload model.
    last_access = {item.key: item for item in later}
    eligible = [
        key
        for key in sorted(initial.keys() & last_access.keys())
        if last_access[key].operation != OBSERVED_DELETE
    ]
    if len(initial) <= targets:
        raise ValueError("snapshot has too few targets or retained records")
    eligible_keys = set(eligible)
    other_keys = sorted(initial.keys() - eligible_keys)
    deleted = frozenset((*eligible, *other_keys)[:targets])
    native_final = frozenset(
        key
        for key in deleted
        if key not in last_access or last_access[key].operation != OBSERVED_DELETE
    )
    return Workload(
        initial,
        tuple(later),
        deleted,
        deleted & eligible_keys,
        native_final,
        dict(sorted(operations.items())),
        minimum_timestamp,
        maximum_timestamp,
        inversions,
        capped,
    )


@dataclass(frozen=True, slots=True)
class Postgres:
    socket: Path
    binaries: dict[str, str]

    def command(self, name: str, *args: str, stdin: str | None = None) -> str:
        result = subprocess.run(
            (self.binaries[name], *args),
            input=stdin,
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
        if result.returncode != 0:
            raise RuntimeError(f"{name} failed: {result.stderr.strip() or result.stdout.strip()}")
        return result.stdout.strip()

    @property
    def connection(self) -> tuple[str, ...]:
        return "-h", str(self.socket), "-p", "5432", "-U", "erasemap_bench"

    def sql(self, name: str, sql: str) -> str:
        return self.command(
            "psql", *self.connection, "-XqAt", "-v", "ON_ERROR_STOP=1", "-d", name, stdin=sql
        )


@contextmanager
def isolated_postgres(root: Path) -> Iterator[Postgres]:
    names = ("initdb", "pg_ctl", "psql", "createdb", "pg_dump", "pg_restore")
    binaries: dict[str, str] = {}
    for name in names:
        binary = shutil.which(name)
        if binary is None:
            raise RuntimeError(f"required PostgreSQL binary not found: {name}")
        binaries[name] = binary
    socket = root / "s"
    socket.mkdir(mode=0o700)
    pg = Postgres(socket, binaries)
    cluster = str(root / "db")
    pg.command("initdb", "-D", cluster, "-U", "erasemap_bench", "--auth=trust", "--no-locale")
    # The private directory isolates the Unix socket from the host database. TCP is disabled.
    pg.command(
        "pg_ctl", "-D", cluster, "-l", str(root / "log"), "-o", f"-k {socket} -h ''", "-w", "start"
    )
    try:
        yield pg
    finally:
        pg.command("pg_ctl", "-D", cluster, "-m", "fast", "-w", "stop")


def copy_rows(table: str, rows: Iterator[tuple[object, ...]]) -> str:
    # All values passed here are bounded integers or flags generated below.
    body = "".join("\t".join(map(str, row)) + "\n" for row in rows)
    return f"COPY {table} FROM STDIN;\n{body}\\.\n"


def delete_targets() -> str:
    return (
        "DELETE FROM records USING deletion_journal WHERE id = subject;"
        "DELETE FROM derivative USING deletion_journal WHERE id = subject;"
    )


def journal(deleted: frozenset[int]) -> str:
    return "CREATE TABLE deletion_journal(subject integer PRIMARY KEY);\n" + copy_rows(
        "deletion_journal", ((key,) for key in sorted(deleted))
    )


def inspect(pg: Postgres, database: str) -> dict[str, object]:
    counts = pg.sql(
        database,
        """
        SELECT (SELECT count(*) FROM records JOIN deletion_journal ON id = subject),
               (SELECT count(*) FROM derivative JOIN deletion_journal ON id = subject),
               (SELECT count(*) FROM records
                WHERE id NOT IN (SELECT subject FROM deletion_journal));
    """,
    )
    primary, derived, retained = map(int, counts.split("|"))
    fingerprints: dict[str, str] = {}
    for table in ("records", "derivative"):
        raw = pg.sql(
            database,
            f"""
            SELECT id, payload_bytes, ttl, md5(payload) FROM {table}
            WHERE id NOT IN (SELECT subject FROM deletion_journal) ORDER BY id;
        """,
        )
        fingerprints[table] = hashlib.sha256(raw.encode()).hexdigest()
    return {
        "primary_targets": primary,
        "derivative_targets": derived,
        "retained": retained,
        "retained_sha256": fingerprints,
    }


def retained_oracle(workload: Workload, *, replay: bool) -> str:
    values = dict(workload.initial)
    if replay:
        for item in workload.replay:
            if item.operation == OBSERVED_DELETE:
                values.pop(item.key, None)
            else:
                values[item.key] = item
    rows = []
    for key, item in sorted(values.items()):
        if key not in workload.deleted:
            checksum = hashlib.md5(b"x" * item.payload_bytes, usedforsecurity=False).hexdigest()
            rows.append(f"{key}|{item.payload_bytes}|{item.ttl}|{checksum}")
    return hashlib.sha256("\n".join(rows).encode()).hexdigest()


def replay_sql(workload: Workload, *, guarded: bool) -> str:
    eligible = (
        "WHERE NOT EXISTS (SELECT 1 FROM deletion_journal WHERE subject = events.id)"
        if guarded
        else ""
    )
    return (
        """
        BEGIN;
        CREATE TEMP TABLE events(
            seq integer, id integer, payload_bytes integer, ttl integer, dropped bool
        );
    """
        + copy_rows(
            "events",
            (
                (
                    seq,
                    item.key,
                    item.payload_bytes,
                    item.ttl,
                    int(item.operation == OBSERVED_DELETE),
                )
                for seq, item in enumerate(workload.replay)
            ),
        )
        + f"""
        CREATE TEMP TABLE latest AS
        SELECT DISTINCT ON (id) id, payload_bytes, ttl, dropped FROM events {eligible}
        ORDER BY id, seq DESC;
        DELETE FROM records USING latest WHERE records.id = latest.id AND latest.dropped;
        INSERT INTO records SELECT id, payload_bytes, ttl, repeat('x', payload_bytes)
        FROM latest WHERE NOT dropped
        ON CONFLICT (id) DO UPDATE SET payload_bytes = EXCLUDED.payload_bytes,
          ttl = EXCLUDED.ttl, payload = EXCLUDED.payload;
        TRUNCATE derivative;
        INSERT INTO derivative SELECT * FROM records;
        COMMIT;
    """
    )


def run_experiment(pg: Postgres, root: Path, workload: Workload) -> dict[str, object]:
    dump = root / "snapshot.dump"
    pg.command("createdb", *pg.connection, "live")
    pg.sql(
        "live",
        """
        CREATE TABLE records(
            id integer PRIMARY KEY, payload_bytes integer, ttl integer, payload text
        );
        CREATE TABLE derivative(LIKE records INCLUDING ALL);
        CREATE TEMP TABLE initial(id integer, payload_bytes integer, ttl integer);
    """
        + copy_rows(
            "initial",
            ((item.key, item.payload_bytes, item.ttl) for item in workload.initial.values()),
        )
        + """
        INSERT INTO records SELECT id, payload_bytes, ttl, repeat('x', payload_bytes) FROM initial;
        INSERT INTO derivative SELECT * FROM records;
    """,
    )
    pg.command("pg_dump", *pg.connection, "--format=custom", "--file", str(dump), "live")
    pg.sql("live", journal(workload.deleted) + delete_targets())
    live = inspect(pg, "live")
    before_hash = retained_oracle(workload, replay=False)
    after_hash = retained_oracle(workload, replay=True)
    before_oracle = dict.fromkeys(("records", "derivative"), before_hash)
    after_oracle = dict.fromkeys(("records", "derivative"), after_hash)
    if not absent(live) or live["retained_sha256"] != before_oracle:
        raise RuntimeError("live deletion or preservation check failed")

    variants: dict[str, object] = {}
    expected_targets = {
        "native": (len(workload.deleted), len(workload.native_final_targets)),
        "restore_sweep": (0, len(workload.replayable_targets)),
        "guarded": (0, 0),
    }
    for name in ("native", "restore_sweep", "guarded"):
        started = perf_counter()
        pg.command("createdb", *pg.connection, name)
        pg.command("pg_restore", *pg.connection, "--exit-on-error", "-d", name, str(dump))
        pg.sql(name, journal(workload.deleted) + (delete_targets() if name != "native" else ""))
        restored = inspect(pg, name)
        pg.sql(name, replay_sql(workload, guarded=name == "guarded"))
        replayed = inspect(pg, name)
        elapsed = perf_counter() - started
        if (
            restored["retained_sha256"] != before_oracle
            or replayed["retained_sha256"] != after_oracle
        ):
            raise RuntimeError(f"{name} altered retained records or derivatives")
        recurrence = not absent(restored) or not absent(replayed)
        observations = PhysicalOutcome(
            primary_absent=live["primary_targets"] == 0,
            derivative_present=live["derivative_targets"] != 0,
            recovery_recurrence=recurrence,
            coverage_complete=True,
            retained_before=int(str(live["retained"])),
            retained_after=int(str(live["retained"])),
        )
        decision = decide_physical_outcome(observations, (RESTORE_CANDIDATE,))
        restore_count, replay_count = expected_targets[name]
        if target_counts(restored) != (restore_count, restore_count) or target_counts(replayed) != (
            replay_count,
            replay_count,
        ):
            raise RuntimeError(f"{name} did not reproduce the expected recovery path")
        if decision.erasemap_verdict != (
            "INCOMPLETE" if restore_count or replay_count else "COMPLETE"
        ):
            raise RuntimeError(f"{name} received a verdict inconsistent with measured recovery")
        variants[name] = {
            "after_restore": restored,
            "after_replay": replayed,
            "seconds": elapsed,
            "audit": asdict(decision),
        }
    missing = decide_physical_outcome(
        PhysicalOutcome(True, False, None, False, 0, 0), (RESTORE_CANDIDATE,)
    )
    if missing.erasemap_verdict != "UNVERIFIED":
        raise RuntimeError("audit claimed a verdict without replay evidence")
    return {
        "live_snapshot": live,
        "restore_variants": variants,
        "with_missing_replay_evidence": missing.erasemap_verdict,
        "postgres_version": pg.sql("live", "SHOW server_version;"),
    }


def absent(report: dict[str, object]) -> bool:
    return target_counts(report) == (0, 0)


def target_counts(report: dict[str, object]) -> tuple[object, object]:
    return report["primary_targets"], report["derivative_targets"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trace", type=Path, required=True)
    parser.add_argument("--expect-sha256", required=True, help="SHA-256 of the upstream CSV")
    parser.add_argument("--cluster", required=True, help="upstream sample name, e.g. cluster003")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--warmup", type=int, default=15_000)
    parser.add_argument("--replay", type=int, default=15_000)
    parser.add_argument("--targets", type=int, default=32)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("output already exists")
    if not args.cluster.startswith("cluster") or not args.cluster[7:].isdecimal():
        parser.error("cluster must be the upstream sample name")
    with args.trace.open("rb") as source:
        input_sha256 = hashlib.file_digest(source, "sha256").hexdigest()
    if input_sha256 != args.expect_sha256:
        parser.error("trace SHA-256 differs from the expected value")
    with Path(__file__).open("rb") as source:
        runner_sha256 = hashlib.file_digest(source, "sha256").hexdigest()
    workload = load_workload(
        args.trace, offset=args.offset, warmup=args.warmup, replay=args.replay, targets=args.targets
    )
    with tempfile.TemporaryDirectory(prefix="era-pg-", dir="/tmp") as temporary:
        root = Path(temporary)
        with isolated_postgres(root) as pg:
            result = run_experiment(pg, root, workload)
    report = {
        "schema": "erasemap-twitter-cache-restore-v2",
        "claim_boundary": (
            "External trace and synthetic values in a project-authored, isolated PostgreSQL lab."
        ),
        "source_url": f"https://github.com/twitter/cache-trace/blob/{TRACE_COMMIT}/samples/2020Mar/{args.cluster}",
        "input_sha256": input_sha256,
        "runner_sha256": runner_sha256,
        "parameters": {
            "offset": args.offset,
            "warmup": args.warmup,
            "replay": args.replay,
            "targets": args.targets,
            "max_payload_bytes": MAX_PAYLOAD_BYTES,
        },
        "trace": {
            "operation_counts": workload.operation_counts,
            "minimum_second": workload.minimum_timestamp,
            "maximum_second": workload.maximum_timestamp,
            "adjacent_timestamp_inversions": workload.timestamp_inversions,
            "capped_values": workload.capped_values,
            "replayable_targets": len(workload.replayable_targets),
        },
        **result,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(report, output, indent=2, sort_keys=True)
        output.write("\n")
    print(f"Verified restore and retained fingerprints for {args.targets} targets: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
