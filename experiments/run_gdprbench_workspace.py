"""Replay the DELETE-by-key projection of the official GDPRbench Customer profile."""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import sqlite3
import statistics
import tarfile
import tempfile
import time
from collections import Counter
from contextlib import closing
from pathlib import Path
from shutil import copyfile
from typing import cast

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from erasemap.recovery_journal import journal_sha256
from erasemap.workspace import LocalErasureWorkspace, WorkspaceError

UPSTREAM_COMMIT = "94d399c099de9819b493fd5e4b553b54376dcead"
UPSTREAM_ARCHIVE = f"https://codeload.github.com/GDPRbench/GDPRbench/tar.gz/{UPSTREAM_COMMIT}"
PAPER = "https://www.vldb.org/pvldb/vol13/p1064-shastri.pdf"
_CORE = "src/core/src/main/java/com/yahoo/ycsb"
PROFILE = "src/workloads/gdpr_customer"
WORKLOAD = f"{_CORE}/workloads/GDPRWorkload.java"
ZIPF = f"{_CORE}/generator/ScrambledZipfianGenerator.java"
MEMBER_HASHES = {
    PROFILE: "afb861692e90cababb4ee579dee495973da80ca0835092442df2d5a0fc3c32f9",
    WORKLOAD: "03ca741241da5cf2d844eaf0cdd2401d10b0c7d418bd703d6f41b0fa1a2ecac2",
    ZIPF: "832906cf17d57709a19b2cdca2afcec872b53c3598d269eb301abe32ca2cdbb6",
    f"{_CORE}/generator/ZipfianGenerator.java": (
        "a167113ec590e776d06eeccdd093290815bf1e339a57539c73bdf9113a4df574"
    ),
    f"{_CORE}/Utils.java": "8d03188237e349561f5857663178fd8a68658bfbde96228730bbe14b4c597075",
}
STORES = ("records", "projection", "managed_snapshot")
_FIELDS = (
    ("PUR", "purcount", "purpose"),
    ("USR", "usrcount", "user"),
    ("OBJ", "objcount", "obj"),
    ("DEC", "deccount", "dec"),
    ("ACL", "aclcount", "acl"),
    ("SHR", "shrcount", "shr"),
    ("SRC", "srccount", "src"),
    ("CAT", "catcount", "cat"),
)


def load_sources(archive_path: Path) -> dict[str, str]:
    sources = {}
    with tarfile.open(archive_path, "r:gz") as archive:
        for relative, digest in MEMBER_HASHES.items():
            member = archive.getmember(f"GDPRbench-{UPSTREAM_COMMIT}/{relative}")
            if not member.isfile() or member.size > 128000:
                raise ValueError(f"Invalid upstream source member {relative}")
            source = archive.extractfile(member)
            if source is None:
                raise ValueError(f"Missing upstream source member {relative}")
            with source:
                data = source.read()
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError(f"SHA-256 mismatch for upstream source {relative}")
            sources[relative] = data.decode("ascii")
    return sources


def _constant(source: str, name: str) -> str:
    match = re.search(rf'\b{name} = "?([\d.]+)L?"?;', source)
    if match is None:
        raise ValueError(f"Missing upstream constant {name}")
    return match[1]


def _java_hash(text: str) -> int:
    result = 0
    for char in text:
        result = (31 * result + ord(char)) & 0xFFFFFFFF
    return result if result < (1 << 31) else result - (1 << 32)


def _record(
    key: int, profile: dict[str, str], field_bytes: int, ttls: list[str]
) -> tuple[str, str, str]:
    values = {field: f"{prefix}{key % int(profile[count])}" for field, count, prefix in _FIELDS}
    values["TTL"] = ttls[key % len(ttls)]
    data = ""
    while len(data) < field_bytes:
        data += str(key)
        data += str(_java_hash(data))
    values["Data"] = data[:field_bytes]
    return values["USR"], f"key{key}", json.dumps(values, sort_keys=True, separators=(",", ":"))


def _scrambled_zipf(source: str, rng: random.Random, keys: int, count: int) -> list[int]:
    theta = float(_constant(source, "USED_ZIPFIAN_CONSTANT"))
    zeta = float(_constant(source, "ZETAN"))
    ranks = int(_constant(source, "ITEM_COUNT")) + 1
    zeta2 = 1 + 0.5**theta
    eta = (1 - (2 / ranks) ** (1 - theta)) / (1 - zeta2 / zeta)
    alpha = 1 / (1 - theta)
    chosen: list[int] = []
    while len(chosen) < count:
        uniform = rng.random()
        scaled = uniform * zeta
        if scaled < 1:
            rank = 0
        elif scaled < zeta2:
            rank = 1
        else:
            rank = int(ranks * (eta * uniform - eta + 1) ** alpha)
        # YCSB uses signed 64-bit FNV-1a for the long rank, then Java Math.abs.
        hashed = 0xCBF29CE484222325
        for byte in rank.to_bytes(8, "little"):
            hashed = ((hashed ^ byte) * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
        signed_hash = hashed if hashed < (1 << 63) else hashed - (1 << 64)
        # GDPRWorkload creates an inclusive upper bound one above the last loaded key,
        # then rejects future keys in nextKeynum.
        key = abs(signed_hash) % (keys + 1)
        if key < keys:
            chosen.append(key)
    return chosen


def _percentiles(values: list[int]) -> dict[str, float | None]:
    ordered = sorted(values)
    if not ordered:
        return {"p50": None, "p95": None}
    return {
        "p50": statistics.median(ordered) / 1e6,
        "p95": ordered[(95 * len(ordered) - 1) // 100] / 1e6,
    }


def _observe(
    db_path: Path, initial: dict[tuple[str, str], str], targets: set[tuple[str, str]]
) -> dict[str, dict[str, int]]:
    retained = {key: value for key, value in initial.items() if key not in targets}
    metrics = {}
    with closing(sqlite3.connect(f"{db_path.absolute().as_uri()}?mode=ro", uri=True)) as db:
        for store in STORES:
            observed = {
                (subject, record): payload
                for subject, record, payload in db.execute(
                    f"SELECT subject_id, record_id, payload FROM {store}"
                )
            }
            metrics[store] = {
                "target_rows_present": len(targets & observed.keys()),
                "retained_rows_expected": len(retained),
                "retained_rows_exact": sum(
                    observed.get(key) == value for key, value in retained.items()
                ),
                "unexpected_rows": len(observed.keys() - initial.keys()),
            }
    return metrics


def _verify_plans(
    workspace: LocalErasureWorkspace, path: Path, plans: list[tuple[str, str]]
) -> dict[str, object]:
    verdicts: Counter[str] = Counter()
    times = []
    false_completions = 0
    with closing(sqlite3.connect(f"{path.absolute().as_uri()}?mode=ro", uri=True)) as reference:
        for plan_id, subject in plans:
            start = time.perf_counter_ns()
            verdict = str(workspace.verify(plan_id)["verdict"])
            times.append(time.perf_counter_ns() - start)
            verdicts[verdict] += 1
            if verdict == "COMPLETE_WITHIN_ENVELOPE" and any(
                reference.execute(
                    f"SELECT 1 FROM {store} WHERE subject_id = ?", (subject,)
                ).fetchone()
                for store in STORES
            ):
                false_completions += 1
    return {
        "verification_ms": _percentiles(times),
        "verdicts": dict(verdicts),
        "complete_verdicts_with_target_residue": false_completions,
    }


def _observe_old_file_restore(
    workspace: LocalErasureWorkspace,
    backup_path: Path,
    initial: dict[tuple[str, str], str],
    targets: set[tuple[str, str]],
    plans: list[tuple[str, str]],
) -> dict[str, object]:
    backup_uri = f"{backup_path.absolute().as_uri()}?mode=ro"
    start = time.perf_counter_ns()
    with closing(sqlite3.connect(backup_uri, uri=True)) as raw:
        raw.execute("PRAGMA schema_version").fetchone()
    raw_open_ms = (time.perf_counter_ns() - start) / 1e6
    raw_old_backup_rows = _observe(backup_path, initial, targets)

    raw_path = backup_path.with_name("raw_full_restore.sqlite")
    start = time.perf_counter_ns()
    with (
        closing(sqlite3.connect(backup_uri, uri=True)) as source,
        closing(sqlite3.connect(raw_path)) as destination,
    ):
        source.backup(destination)
    raw_restore_ms = (time.perf_counter_ns() - start) / 1e6

    restored_path = backup_path.with_name("guarded_full_restore.sqlite")
    start = time.perf_counter_ns()
    result = workspace.restore(backup_path, restored_path)
    guarded_restore_ms = (time.perf_counter_ns() - start) / 1e6
    before_replay = _observe(restored_path, initial, targets)
    restored = LocalErasureWorkspace(restored_path)
    start = time.perf_counter_ns()
    replay_count = restored.replay()
    replay_ms = (time.perf_counter_ns() - start) / 1e6
    return {
        "raw_open": {"open_schema_ms": raw_open_ms, "physical_rows": raw_old_backup_rows},
        "raw_sqlite_backup_copy": {
            "restore_ms": raw_restore_ms,
            "physical_rows": _observe(raw_path, initial, targets),
        },
        "erasemap_guarded": {
            "restore_ms": guarded_restore_ms,
            "result": result,
            "before_replay": before_replay,
            "after_replay": _observe(restored_path, initial, targets),
            "replay_eligible_rows": replay_count,
            "replay_ms": replay_ms,
            "proofs": _verify_plans(restored, restored_path, plans),
        },
    }


def _observe_offline_recovery(
    backup_path: Path,
    raw_journal: bytes,
    old_journal: bytes,
    public_key: Ed25519PublicKey,
    initial: dict[tuple[str, str], str],
    targets: set[tuple[str, str]],
    plans: list[tuple[str, str]],
    *,
    bind_backup: bool,
) -> dict[str, object]:
    restored_path = backup_path.with_name("offline_restore.sqlite")
    checkpoint = journal_sha256(raw_journal)

    def restore(source: Path, journal: bytes) -> dict[str, object]:
        return LocalErasureWorkspace.restore_from_journal(
            source,
            restored_path,
            raw_journal=journal,
            public_key=public_key,
            expected_sha256=checkpoint,
            require_backup_binding=bind_backup,
        )

    try:
        restore(backup_path, old_journal)
    except WorkspaceError as error:
        if "pinned checkpoint" not in str(error):
            raise
        if restored_path.exists():
            raise RuntimeError("a rejected journal published a database") from None
    else:
        raise RuntimeError("an older signed journal matched the current checkpoint")

    if bind_backup:
        retained = initial.keys() - targets
        subject, record = min(retained or initial.keys())
        modified = backup_path.with_name("offline_backup_modified.sqlite")
        copyfile(backup_path, modified)
        with closing(sqlite3.connect(modified)) as handle, handle:
            handle.execute(
                "UPDATE records SET payload = payload || ? WHERE subject_id = ? AND record_id = ?",
                (" fixture marker", subject, record),
            )
            if handle.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                raise RuntimeError("the modified backup must remain valid SQLite")
        try:
            restore(modified, raw_journal)
        except WorkspaceError as error:
            if "backup SHA-256 checksum" not in str(error):
                raise
            if restored_path.exists():
                raise RuntimeError("a backup with a mismatched checksum was published") from None
        else:
            raise RuntimeError("the changed backup was accepted by the signed checkpoint")

    start = time.perf_counter_ns()
    result = restore(backup_path, raw_journal)
    duration_ms = (time.perf_counter_ns() - start) / 1e6
    before_replay = _observe(restored_path, initial, targets)
    restored = LocalErasureWorkspace(restored_path)
    replay_count = restored.replay()
    return {
        "earlier_signed_journal_rejected": True,
        **({"modified_backup_rejected": True} if bind_backup else {}),
        "current_journal_bytes": len(raw_journal),
        "current_journal_sha256": checkpoint,
        "restore_ms": duration_ms,
        "result": result,
        "before_replay": before_replay,
        "after_replay": _observe(restored_path, initial, targets),
        "replay_eligible_rows": replay_count,
        "proofs": _verify_plans(restored, restored_path, plans),
    }


def run(
    archive: Path,
    directory: Path,
    *,
    seed: int,
    records: int,
    operations: int,
    offline_recovery: bool = False,
    bind_backup: bool = False,
) -> dict[str, object]:
    sources = load_sources(archive)
    profile = dict(
        line.split("=", 1)
        for raw in sources[PROFILE].splitlines()
        if (line := raw.strip()) and not line.startswith("#")
    )
    weights = {
        name.removesuffix("proportion"): float(value)
        for name, value in profile.items()
        if name.endswith("proportion") and float(value) > 0
    }
    if not 2 <= records <= int(profile["recordcount"]):
        raise ValueError("Records must be between 2 and the upstream default")
    if not 1 <= operations <= int(profile["operationcount"]):
        raise ValueError("Operations must be between 1 and the upstream default")
    field_bytes = int(_constant(sources[WORKLOAD], "FIELD_LENGTH_PROPERTY_DEFAULT"))
    ttl_match = re.search(
        r'case 1: fieldnames.add\("TTL"\);.*?Arrays.asList\((.*?)\)', sources[WORKLOAD], re.S
    )
    if ttl_match is None:
        raise ValueError("Missing upstream TTL field values")
    ttls = re.findall(r'"(\d+)"', ttl_match[1])
    rng = random.Random(seed)
    counts = Counter(rng.choices(list(weights), weights=list(weights.values()), k=operations))
    keys = _scrambled_zipf(sources[ZIPF], rng, records, counts["delete"])
    if not keys:
        raise ValueError("The bounded operation draw contained no deletes; raise --operations")

    record_rows = [_record(key, profile, field_bytes, ttls) for key in range(records)]
    initial = {(subject, record): payload for subject, record, payload in record_rows}
    if len({subject for subject, _, _ in record_rows}) != records:
        raise ValueError(
            "The record-key to full-subject projection requires one record per subject"
        )
    targets = {(record_rows[key][0], record_rows[key][1]) for key in keys}
    unique_keys = list(dict.fromkeys(keys))
    workspace_path = directory / "erasemap.sqlite"
    workspace = LocalErasureWorkspace.initialize(workspace_path)
    for row in record_rows:
        workspace.put(*row)
    workspace.snapshot()
    backup_path = directory / "prior_workspace_backup.sqlite"
    workspace.backup(backup_path)
    signing_key = Ed25519PrivateKey.generate() if offline_recovery or bind_backup else None
    old_journal = workspace.export_recovery_journal(signing_key) if signing_key else b""
    baseline_paths = {
        "sqlite_source_only": directory / "sqlite_source_only.sqlite",
        "sqlite_all_three_stores": directory / "sqlite_all_three_stores.sqlite",
    }
    for path in baseline_paths.values():
        with (
            closing(sqlite3.connect(workspace_path)) as source,
            closing(sqlite3.connect(path)) as dest,
        ):
            source.backup(dest)

    arms = {}
    plans: list[tuple[str, str]] = []
    final_proofs: dict[str, object] = {}
    for arm, path in {"erasemap": workspace_path, **baseline_paths}.items():
        initial_state = _observe(path, initial, targets)
        if any(
            m["target_rows_present"] != len(targets)
            or m["retained_rows_exact"] != records - len(targets)
            or m["unexpected_rows"]
            for m in initial_state.values()
        ):
            raise RuntimeError(f"Fixture rows do not match the generated reference for {arm}")
        times = []
        affected = STORES if arm == "sqlite_all_three_stores" else ("records",)
        for key in unique_keys:
            subject, record, _ = record_rows[key]
            start = time.perf_counter_ns()
            if arm == "erasemap":
                plan = workspace.prepare(subject)
                plan_id = cast(str, plan["plan_id"])
                workspace.approve(plan_id, cast(str, plan["plan_digest"]))
                workspace.execute(plan_id)
                plans.append((plan_id, subject))
            else:
                with closing(sqlite3.connect(path)) as db, db:
                    for store in affected:
                        db.execute(
                            f"DELETE FROM {store} WHERE subject_id = ? AND record_id = ?",
                            (subject, record),
                        )
            times.append(time.perf_counter_ns() - start)
        before = _observe(path, initial, targets)
        start = time.perf_counter_ns()
        if arm == "erasemap":
            workspace = LocalErasureWorkspace(path)
            workspace.replay()
        else:
            with closing(sqlite3.connect(path)) as db, db:
                for store in STORES[:2]:
                    db.execute(f"INSERT OR IGNORE INTO {store} SELECT * FROM managed_snapshot")
        replay_ms = (time.perf_counter_ns() - start) / 1e6
        after = _observe(path, initial, targets)
        proofs = _verify_plans(workspace, path, plans) if arm == "erasemap" else {}
        if arm == "erasemap":
            final_proofs = proofs
        arms[arm] = {
            "before_replay": before,
            "after_replay": after,
            "source_rows_recreated": after["records"]["target_rows_present"]
            - before["records"]["target_rows_present"],
            "delete_transaction_ms": _percentiles(times),
            "delete_transaction_ns_each": times,
            "replay_ms": replay_ms,
            "post_replay_verification_ms": proofs.get("verification_ms", _percentiles([])),
            "post_replay_verdicts": proofs.get("verdicts", {}),
        }

    full_restore = _observe_old_file_restore(workspace, backup_path, initial, targets, plans)
    offline_result: dict[str, object] = {}
    if signing_key is not None:
        current = workspace.export_recovery_journal(
            signing_key,
            backup_path=backup_path if bind_backup else None,
        )
        workspace_path.rename(directory / "quarantined_original.sqlite")
        offline_result["offline_recovery"] = _observe_offline_recovery(
            backup_path,
            current,
            old_journal,
            signing_key.public_key(),
            initial,
            targets,
            plans,
            bind_backup=bind_backup,
        )
    with archive.open("rb") as source:
        archive_hash = hashlib.file_digest(source, "sha256").hexdigest()
    return {
        "experiment": "project-authored SQLite adaptation of GDPRbench Customer DELETE",
        "sources": {
            "paper": PAPER,
            "commit": UPSTREAM_COMMIT,
            "archive_url": UPSTREAM_ARCHIVE,
            "archive_sha256": archive_hash,
            "members_sha256": MEMBER_HASHES,
        },
        "workload": {
            "seed": seed,
            "upstream_default_records": int(profile["recordcount"]),
            "upstream_default_operations": int(profile["operationcount"]),
            "records": records,
            "operations_drawn": operations,
            "operation_weights": weights,
            "operation_counts_drawn": dict(counts),
            "operations_not_run": {
                name: count for name, count in counts.items() if name != "delete"
            },
            "delete_requests": len(keys),
            "duplicate_deletes_not_run": len(keys) - len(unique_keys),
            "drawn_delete_record_keys": [f"key{key}" for key in keys],
            "executed_record_keys": [f"key{key}" for key in unique_keys],
            "distinct_subjects_erased": len(unique_keys),
            "synthetic_data_bytes_per_record": field_bytes,
        },
        "scope": {
            "mapping": "by-key deletion mapped to subject erasure for one-to-one loaded ownership",
            "adapter_differences": [
                "seeded Python draws implement the scrambled Zipf formula",
                "non-delete operations and duplicate requests were excluded",
                "synthetic metadata serialized as text; no TTL scheduler or metadata authorization",
                "synthetic approval excludes operator time; one writer and one replay",
                "direct SQLite arms lack the product's approval, tombstones, and evidence overhead",
            ],
            "observation": (
                "direct SQLite comparison against generated record, owner and payload tuples"
            ),
        },
        "arms": arms,
        "full_file_restore": full_restore,
        **offline_result,
        "erasemap_complete_verdicts_with_target_residue": final_proofs[
            "complete_verdicts_with_target_residue"
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--records", type=int, default=10000)
    parser.add_argument("--operations", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--offline-recovery", action="store_true")
    parser.add_argument(
        "--bind-backup",
        action="store_true",
        help="check exact backup bytes during offline recovery",
    )
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="erasemap-gdprbench-") as directory:
        report = run(
            args.archive,
            Path(directory),
            seed=args.seed,
            records=args.records,
            operations=args.operations,
            offline_recovery=args.offline_recovery,
            bind_backup=args.bind_backup,
        )
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
