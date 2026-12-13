#!/usr/bin/env python3
"""Offline, source-pinned recovery comparison using K9db's published fixture answers."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

REPO = Path(__file__).resolve().parents[2]
WORKSPACE_ROOT = REPO.parents[2]
UPSTREAM = Path(__file__).resolve().parent / "upstream"
RESULT = REPO / "benchmark/results/k9db-recovery.json"
SOURCE_COMMIT = "df2bcdffa05f70f508fad95a11e2a6de8a7efe14"

sys.path.insert(0, str(REPO / "src"))


@dataclass(frozen=True)
class FixtureSpec:
    name: str
    subject_tables: dict[str, tuple[str, ...]]
    owner_table_column: dict[str, tuple[str, str]]
    accessor_table_column: dict[str, tuple[str, str]]
    columns: dict[str, tuple[str, ...]]
    primary_key: dict[str, str]
    required_schema: tuple[str, ...]


ECOMMERCE = FixtureSpec(
    name="delf_ecommerce",
    subject_tables={"admins": ("id", "name"), "customers": ("id", "name")},
    owner_table_column={
        "admins": ("admins", "id"),
        "customers": ("customers", "id"),
        "spi": ("customers", "customer_id"),
        "ppi": ("admins", "admin_id"),
    },
    accessor_table_column={
        "spi": ("admins", "admin_id"),
        "ppi": ("customers", "customer_id"),
    },
    columns={
        "admins": ("id", "name"),
        "customers": ("id", "name"),
        "spi": ("id", "customer_id", "admin_id", "message"),
        "ppi": ("id", "admin_id", "customer_id", "message"),
    },
    primary_key={"admins": "id", "customers": "id", "spi": "id", "ppi": "id"},
    required_schema=(
        "CREATE DATA_SUBJECT TABLE admins",
        "CREATE DATA_SUBJECT TABLE customers",
        "FOREIGN KEY (customer_id) OWNED_BY customers(id)",
        "FOREIGN KEY (admin_id) ACCESSED_BY admins(id)",
        "FOREIGN KEY (admin_id) OWNED_BY admins(id)",
        "FOREIGN KEY (customer_id) ACCESSED_BY customers(id)",
    ),
)

MEDICAL = FixtureSpec(
    name="delf_medical_retain",
    subject_tables={"doctors": ("id", "name"), "patients": ("id", "name")},
    owner_table_column={
        "doctors": ("doctors", "id"),
        "patients": ("patients", "id"),
        "chat": ("patients", "patient_id"),
    },
    accessor_table_column={"chat": ("doctors", "doctor_id")},
    columns={
        "doctors": ("id", "name"),
        "patients": ("id", "name"),
        "chat": ("id", "patient_id", "doctor_id", "message"),
    },
    primary_key={"doctors": "id", "patients": "id", "chat": "id"},
    required_schema=(
        "CREATE DATA_SUBJECT TABLE doctors",
        "CREATE DATA_SUBJECT TABLE patients",
        "FOREIGN KEY (patient_id) OWNED_BY patients(id)",
        "FOREIGN KEY (doctor_id) ACCESSED_BY doctors(id)",
    ),
)


class FixtureError(ValueError):
    """Pinned fixture data did not fit the frozen parser/protocol."""


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _verify_sources() -> dict[str, Any]:
    manifest = json.loads((UPSTREAM / "SOURCES.json").read_text(encoding="utf-8"))
    if manifest.get("commit") != SOURCE_COMMIT or manifest.get("tag") != "osdi2023":
        raise FixtureError("The K9db source pin differs from the frozen protocol.")
    checked = 0
    for relative, expected in manifest["files"].items():
        path = UPSTREAM / relative
        raw = path.read_bytes()
        sha256 = hashlib.sha256(raw).hexdigest()
        git_blob = hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest()
        if sha256 != expected["sha256"] or git_blob != expected["git_blob_sha1"]:
            raise FixtureError(f"Pinned source hash mismatch: {relative}")
        checked += 1
    return {"commit": SOURCE_COMMIT, "tag": "osdi2023", "licensed_files_verified": checked}


def _split_values(source: str) -> tuple[Any, ...]:
    values: list[Any] = []
    i = 0
    while i < len(source):
        while i < len(source) and source[i].isspace():
            i += 1
        if i >= len(source):
            break
        if source[i] == "'":
            i += 1
            chars: list[str] = []
            while i < len(source):
                if source[i] == "'":
                    if i + 1 < len(source) and source[i + 1] == "'":
                        chars.append("'")
                        i += 2
                        continue
                    i += 1
                    break
                chars.append(source[i])
                i += 1
            else:
                raise FixtureError("Unterminated string in a pinned input row.")
            values.append("".join(chars))
        else:
            match = re.match(r"(?:-?[0-9]+|NULL)", source[i:], flags=re.IGNORECASE)
            if match is None:
                raise FixtureError("Unsupported literal in a pinned input row.")
            token = match.group(0)
            values.append(None if token.upper() == "NULL" else int(token))
            i += len(token)
        while i < len(source) and source[i].isspace():
            i += 1
        if i == len(source):
            break
        if source[i] != ",":
            raise FixtureError("Unsupported SQL syntax in a pinned input row.")
        i += 1
    return tuple(values)


INSERT_RE = re.compile(
    r"^INSERT\s+INTO\s+([A-Za-z_][A-Za-z0-9_]*)\s*"
    r"(?:\(([^)]*)\)\s*)?VALUES\s*\((.*)\)\s*;\s*$",
    flags=re.IGNORECASE,
)


def _parse_inserts(spec: FixtureSpec) -> list[dict[str, Any]]:
    directory = UPSTREAM / spec.name
    schema = (directory / "schema.sql").read_text(encoding="utf-8")
    for required in spec.required_schema:
        if required not in schema:
            raise FixtureError(f"Schema annotation mismatch in {spec.name}: {required}")
    rows: list[dict[str, Any]] = []
    for line_number, line in enumerate(
        (directory / "inserts.sql").read_text(encoding="utf-8").splitlines(), 1
    ):
        if not line.strip():
            continue
        match = INSERT_RE.fullmatch(line.strip())
        if match is None:
            raise FixtureError(
                f"Non-allow-listed input syntax at {spec.name}/inserts.sql:{line_number}"
            )
        table, explicit_columns, value_source = match.groups()
        table = table.lower()
        if table not in spec.columns:
            raise FixtureError(f"Unknown source table {table!r} in {spec.name}.")
        columns = (
            tuple(part.strip().lower() for part in explicit_columns.split(","))
            if explicit_columns
            else spec.columns[table]
        )
        if columns != spec.columns[table]:
            raise FixtureError(f"Unexpected input columns for {spec.name}.{table}: {columns}")
        values = _split_values(value_source)
        if len(values) != len(columns):
            raise FixtureError(f"Column/value count mismatch for {spec.name}.{table}.")
        row = dict(zip(columns, values, strict=True))
        owner_table, owner_column = spec.owner_table_column[table]
        subject_id = f"{owner_table}:{row[owner_column]}"
        record_id = f"{table}:{row[spec.primary_key[table]]}"
        payload = _canonical({"table": table, "values": row})
        rows.append({
            "table": table,
            "columns": columns,
            "values": row,
            "owner_subject": subject_id,
            "record_id": record_id,
            "payload": payload,
        })
    keys = [(row["table"], row["record_id"]) for row in rows]
    if not rows or len(set(keys)) != len(keys):
        raise FixtureError(f"Empty or duplicate logical rows in {spec.name}.")
    return rows


QUERY_RE = re.compile(r"^GDPR\s+(GET|FORGET)\s+([A-Za-z_][A-Za-z0-9_]*)\s+([0-9]+);$", re.I)


def _parse_queries(spec: FixtureSpec) -> list[dict[str, Any]]:
    queries: list[dict[str, Any]] = []
    for line_number, line in enumerate(
        (UPSTREAM / spec.name / "queries.sql").read_text(encoding="utf-8").splitlines(), 1
    ):
        if not line.strip():
            continue
        match = QUERY_RE.fullmatch(line.strip())
        if match is None:
            raise FixtureError(
                f"Non-allow-listed query syntax at {spec.name}/queries.sql:{line_number}"
            )
        action, table, subject_key = match.groups()
        queries.append({"action": action.upper(), "table": table.lower(), "key": int(subject_key)})
    return queries


def _parse_expected(spec: FixtureSpec) -> list[list[tuple[str, ...]]]:
    groups: list[list[tuple[str, ...]]] = []
    current: list[tuple[str, ...]] = []
    for raw in (UPSTREAM / spec.name / "queries.txt").read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line == ";":
            groups.append(current)
            current = []
        else:
            current.append(tuple(line.split("|")))
    if current:
        raise FixtureError(f"Expected-output file {spec.name}/queries.txt lacks a final delimiter.")
    return groups


def _tuple_for_row(row: dict[str, Any]) -> tuple[str, ...]:
    return tuple(
        "NULL" if row["values"][column] is None else str(row["values"][column])
        for column in row["columns"]
    )


def _visible_rows(
    spec: FixtureSpec, rows: list[dict[str, Any]], subject_id: str
) -> list[dict[str, Any]]:
    """Project one GDPR GET from declared owner/accessor fields (no mutation)."""
    root_table = subject_id.split(":", 1)[0]
    root_exists = any(
        row["table"] == root_table and row["owner_subject"] == subject_id for row in rows
    )
    if not root_exists:
        return []
    visible = []
    for row in rows:
        if row["owner_subject"] == subject_id:
            visible.append(row)
            continue
        accessor = spec.accessor_table_column.get(row["table"])
        if accessor is not None:
            accessor_table, accessor_column = accessor
            if f"{accessor_table}:{row['values'][accessor_column]}" == subject_id:
                visible.append(row)
    return visible


def _map_gold_rows(
    spec: FixtureSpec, rows: list[dict[str, Any]], expected: list[list[tuple[str, ...]]]
) -> list[list[dict[str, Any]]]:
    by_tuple: dict[tuple[str, ...], list[dict[str, Any]]] = {}
    for row in rows:
        by_tuple.setdefault(_tuple_for_row(row), []).append(row)
    mapped: list[list[dict[str, Any]]] = []
    for output in expected:
        result_rows: list[dict[str, Any]] = []
        for value_tuple in output:
            if value_tuple[0].startswith("update # = ") or value_tuple == ("!error!",):
                continue
            candidates = by_tuple.get(value_tuple, [])
            if len(candidates) != 1:
                raise FixtureError(
                    f"Expected row in {spec.name} maps to {len(candidates)} source rows: "
                    f"{value_tuple!r}"
                )
            result_rows.append(candidates[0])
        mapped.append(result_rows)
    return mapped


def _case_analysis(spec: FixtureSpec) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    rows = _parse_inserts(spec)
    queries = _parse_queries(spec)
    expected = _parse_expected(spec)
    if len(queries) != len(expected):
        raise FixtureError(f"Query/expected group counts differ for {spec.name}.")
    forgets = [i for i, query in enumerate(queries) if query["action"] == "FORGET"]
    if len(forgets) != 1:
        raise FixtureError(
            f"Expected one source deletion case in {spec.name}, found {len(forgets)}."
        )
    forget_index = forgets[0]
    forgotten_table = queries[forget_index]["table"]
    subject_id = f"{forgotten_table}:{queries[forget_index]['key']}"
    mapped = _map_gold_rows(spec, rows, expected)
    source_keys = {(row["table"], row["record_id"]) for row in rows}
    all_gold_keys = {
        (row["table"], row["record_id"])
        for group in mapped
        for row in group
    }
    survivor_rows = [row for row in rows if row["owner_subject"] != subject_id]
    survivor_keys = {(row["table"], row["record_id"]) for row in survivor_rows}
    post_get_indices = [
        i for i in range(forget_index + 1, len(queries)) if queries[i]["action"] == "GET"
    ]
    post_rows_by_query = [(i, mapped[i]) for i in post_get_indices]
    post_keys = {
        (row["table"], row["record_id"])
        for _, output_rows in post_rows_by_query
        for row in output_rows
    }
    post_target_rows = [
        row
        for _, output_rows in post_rows_by_query
        for row in output_rows
        if row["owner_subject"] == subject_id
    ]
    forget_response = expected[forget_index]
    expected_update = (
        f"update # = {len([row for row in rows if row['owner_subject'] == subject_id])}"
    )
    gold_update_matches_owner_rows = forget_response == [(expected_update,)]
    disposition = "ELIGIBLE"
    summary = {
        "family": spec.name,
        "source_query_count": len(queries),
        "source_forget_count": 1,
        "forgotten_subject": subject_id,
        "input_logical_rows": len(rows),
        "input_rows_by_owner": dict(sorted(Counter(row["owner_subject"] for row in rows).items())),
        "source_output_rows_by_query": [
            {
                "index": index + 1,
                "action": queries[index]["action"],
                "table": queries[index]["table"],
                "subject_key": queries[index]["key"],
                "rows": len(mapped[index]),
            }
            for index in range(len(queries))
        ],
        "source_all_queries_cover_input": all_gold_keys == source_keys,
        "source_input_rows_not_observed_by_any_get": sorted(
            [list(key) for key in source_keys - all_gold_keys]
        ),
        "source_post_forget_gold_union_unique_rows": len(post_keys),
        "input_derived_retained_rows": len(survivor_keys),
        "source_post_forget_gold_union_equals_full_retained_inventory": post_keys == survivor_keys,
        "input_derived_retained_rows_not_observed_in_post_forget_gold_union": sorted(
            [list(key) for key in survivor_keys - post_keys]
        ),
        "source_post_forget_gold_rows_outside_input_derived_retention": sorted(
            [list(key) for key in post_keys - survivor_keys]
        ),
        "source_post_forget_target_owned_rows": sorted(
            row["record_id"] for row in post_target_rows
        ),
        "source_forget_update_count_matches_input_derived_owned_rows": (
            gold_update_matches_owner_rows
        ),
        "source_forget_update_gold": [list(row) for row in forget_response],
        "input_derived_forgotten_rows": len(rows) - len(survivor_rows),
        "disposition": disposition,
        "unsupported_reasons": [],
    }
    return {
        "summary": summary,
        "rows": rows,
        "retained_rows": survivor_rows,
        "queries": queries,
        "expected": expected,
        "mapped": mapped,
        "post_rows_by_query": post_rows_by_query,
        "spec": spec,
        "forget_index": forget_index,
    }, rows


def _run_erasemap(case: dict[str, Any]) -> dict[str, Any]:
    from erasemap.recovery_journal import journal_sha256
    from erasemap.workspace import LocalErasureWorkspace

    with tempfile.TemporaryDirectory(prefix="erasemap-k9db-recovery-") as temporary:
        directory = Path(temporary)
        live_path = directory / "live.sqlite"
        backup_path = directory / "before-delete.sqlite"
        recovered_path = directory / "recovered.sqlite"
        workspace = LocalErasureWorkspace.initialize(live_path)
        rows = case["rows"]
        for row in rows:
            workspace.put(row["owner_subject"], row["record_id"], row["payload"])
        snapshot_count = workspace.snapshot()
        if snapshot_count != len(rows):
            raise AssertionError(
                f"Managed snapshot count {snapshot_count} != input rows {len(rows)}"
            )
        workspace.backup(backup_path)

        target = case["summary"]["forgotten_subject"]
        plan = workspace.prepare(target)
        plan_id = plan["plan_id"]
        plan_digest = plan["plan_digest"]
        workspace.approve(plan_id, plan_digest)
        executed = workspace.execute(plan_id)
        if executed.get("state") != "executed" or executed.get("tombstone_present") is not True:
            raise AssertionError(
                "The normal EraSeMap workspace delete did not commit its tombstone."
            )

        key = Ed25519PrivateKey.generate()
        signed_journal = workspace.export_recovery_journal(key, backup_path=backup_path)
        bound_restore = LocalErasureWorkspace.restore_from_journal(
            backup_path,
            recovered_path,
            raw_journal=signed_journal,
            public_key=key.public_key(),
            expected_sha256=journal_sha256(signed_journal),
            require_backup_binding=True,
        )
        recovered = LocalErasureWorkspace(recovered_path)
        replay_count = recovered.replay()
        verification = recovered.verify(plan_id)

        expected = {
            (row["owner_subject"], row["record_id"], row["payload"])
            for row in case["retained_rows"]
        }
        actual_by_store: dict[str, list[tuple[str, str, str]]] = {}
        differences: dict[str, dict[str, list[list[str]]]] = {}
        with sqlite3.connect(recovered_path) as db:
            for store in ("records", "projection", "managed_snapshot"):
                actual = db.execute(
                    f"SELECT subject_id, record_id, payload FROM {store} "
                    "ORDER BY subject_id, record_id"
                ).fetchall()
                actual_by_store[store] = actual
                actual_set = set(actual)
                if actual_set != expected or len(actual) != len(expected):
                    differences[store] = {
                        "missing_expected": [list(row) for row in sorted(expected - actual_set)],
                        "unexpected_actual": [list(row) for row in sorted(actual_set - expected)],
                    }
        if differences:
            raise AssertionError(
                f"Recovered row values differ from the K9db source-gold union: {differences}"
            )
        if replay_count != len(expected):
            raise AssertionError(
                f"Replay count {replay_count} != retained source rows {len(expected)}"
            )
        if verification.get("verdict") != "COMPLETE_WITHIN_ENVELOPE":
            raise AssertionError(
                f"Recovered target verification was {verification.get('verdict')!r}"
            )
        target_counts = recovered.inspect(target)["counts"]
        if target_counts != {"records": 0, "projection": 0, "managed_snapshot": 0}:
            raise AssertionError(f"Target rows returned after restore/replay: {target_counts}")

        owner_counts = Counter(row["owner_subject"] for row in case["retained_rows"])
        actual_rows: list[dict[str, Any]] = []
        source_by_full = {
            (row["owner_subject"], row["record_id"], row["payload"]): row for row in rows
        }
        for owner, record_id, payload in actual_by_store["records"]:
            source_row = source_by_full.get((owner, record_id, payload))
            if source_row is None:
                raise AssertionError("Recovered workspace contains a row absent from input values.")
            actual_rows.append(source_row)

        spec: FixtureSpec = case["spec"]
        query_comparisons = []
        for index, query in enumerate(case["queries"]):
            if query["action"] != "GET":
                continue
            subject_id = f"{query['table']}:{query['key']}"
            expected_rows = case["mapped"][index]
            if index < case["forget_index"]:
                projected = _visible_rows(spec, rows, subject_id)
                phase = "before_forget_input_projection"
            else:
                projected = _visible_rows(spec, actual_rows, subject_id)
                phase = "after_restore_replay"
            expected_tuples = Counter(_tuple_for_row(row) for row in expected_rows)
            actual_tuples = Counter(_tuple_for_row(row) for row in projected)
            missing = expected_tuples - actual_tuples
            extra = actual_tuples - expected_tuples
            query_comparisons.append(
                {
                    "query_index": index + 1,
                    "phase": phase,
                    "query": f"GDPR GET {query['table']} {query['key']}",
                    "gold_rows": sum(expected_tuples.values()),
                    "projected_rows": sum(actual_tuples.values()),
                    "full_value_match": not missing and not extra,
                    "missing_from_projected_view": [
                        list(row) for row, count in sorted(missing.items()) for _ in range(count)
                    ],
                    "unexpected_in_projected_view": [
                        list(row) for row, count in sorted(extra.items()) for _ in range(count)
                    ],
                }
            )

        forget_index = case["forget_index"]
        expected_forget = case["expected"][forget_index]
        expected_update = int(expected_forget[0][0].split("=", 1)[1].strip())
        observed_update = executed["erased_counts"]["records"]
        store_invariant = all(
            set(rows_in_store) == expected and len(rows_in_store) == len(expected)
            for rows_in_store in actual_by_store.values()
        )
        preflight_ok = all(
            item["full_value_match"]
            for item in query_comparisons
            if item["phase"] == "before_forget_input_projection"
        )
        postquery_ok = all(
            item["full_value_match"]
            for item in query_comparisons
            if item["phase"] == "after_restore_replay"
        )
        update_count_match = observed_update == expected_update
        return {
            "normal_workspace_delete_state": executed["state"],
            "signed_backup_binding_required_and_verified": bool(
                bound_restore.get("verified_backup_sha256")
            ),
            "journal_tombstones_applied": bound_restore["tombstones_applied"],
            "restore_erased_counts": bound_restore["erased_counts"],
            "normal_replay_invocations": 1,
            "normal_replay_rows": replay_count,
            "verification_verdict": verification["verdict"],
            "forgotten_subject_after_replay_counts": target_counts,
            "expected_retained_rows": len(expected),
            "observed_rows_per_store": {
                store: len(rows) for store, rows in actual_by_store.items()
            },
            "full_owner_key_record_id_and_payload_match": True,
            "retained_rows_by_owner": dict(sorted(owner_counts.items())),
            "all_three_stores_match_input_derived_owner_retention": store_invariant,
            "upstream_forget_update_count": expected_update,
            "erasemap_records_erased_count": observed_update,
            "forget_update_count_match": update_count_match,
            "predelete_query_projection_matches_gold": preflight_ok,
            "postrestore_query_projection_matches_gold": postquery_ok,
            "query_comparisons": query_comparisons,
            "case_pass": store_invariant and update_count_match and preflight_ok and postquery_ok,
        }


def main() -> int:
    source_pin = _verify_sources()
    analyses = [_case_analysis(ECOMMERCE), _case_analysis(MEDICAL)]
    summaries = [analysis[0]["summary"] for analysis in analyses]
    if len(analyses) != 2 or any(
        analysis[0]["summary"]["disposition"] != "ELIGIBLE" for analysis in analyses
    ):
        raise AssertionError(
            "Pinned source rows cannot be parsed/mapped under the fixed v2 structural rule."
        )
    comparisons = []
    for analysis in analyses:
        result_for_case = _run_erasemap(analysis[0])
        comparisons.append({"family": analysis[0]["summary"]["family"], **result_for_case})
    failed = [case for case in comparisons if not case["case_pass"]]
    result = {
        "protocol": {
            "id": "k9db-osdi23-two-delf-forget-cases-v2",
            "source": source_pin,
            "method": (
                "all source cases included; source-owned rows map from fixed schema annotations; "
                "source GETs are compared query-by-query through a schema-derived read-side "
                "projection"
            ),
            "held_out": ["tests/data/varown"],
            "no_network": True,
            "no_third_party_binary_or_sql_executed": True,
        },
        "tally": {
            "total_cases": len(analyses),
            "eligible_cases": len(analyses),
            "unsupported_cases": 0,
            "failed_cases": len(failed),
            "passed_cases": len(analyses) - len(failed),
        },
        "cases": summaries,
        "erasemap_comparison": comparisons,
        "interpretation": [
            (
                "The source schemas, input rows, query sequences, test drivers, and expected "
                "answers are upstream-authored K9db OSDI 2023 fixtures. The strict parser, row "
                "mapping, access-view projection, and comparator are project-authored."
            ),
            (
                "Both frozen cases ran through the normal EraSeMap managed workspace deletion, "
                "signed backup-bound restore, and replay path. A store inventory match does not "
                "substitute for the per-query source-answer comparison."
            ),
            (
                "The comparison is local and bounded to these two fixtures. K9db was not executed; "
                "this is not an independent human evaluation, legal/policy certification, timing "
                "comparison, or production deployment result."
            ),
        ],
    }
    RESULT.parent.mkdir(parents=True, exist_ok=True)
    RESULT.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
