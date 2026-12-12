"""Compare ordinary and journal-aware SQLite recovery on the pinned Chinook invoices."""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from decimal import Decimal
from pathlib import Path

from erasemap.workspace import LocalErasureWorkspace

COMMIT = "7f67772503d71ba90f19283c38e93923addb43fa"
SOURCE_PATH = "ChinookDatabase/DataSources/Chinook_Sqlite.sqlite"
DATABASE_SHA256 = "7651ba378ac2fcd0dfc3c66fb101f7a7eed3ba39a612ec642b96e20702061f15"
STORES = ("records", "projection", "managed_snapshot")


def readonly(path: Path) -> str:
    return f"{path.resolve().as_uri()}?mode=ro&immutable=1"


def observe(source_path: Path, workspace_path: Path) -> dict[str, dict[str, int]]:
    # Derive identity, ownership and serialized payload independently on the source side.
    oracle = """WITH expected AS (
        SELECT CAST(CustomerId AS TEXT) AS subject_id, CAST(InvoiceId AS TEXT) AS record_id,
               json_object('InvoiceDate', InvoiceDate, 'Total', printf('%.2f', Total)) AS payload,
               (CustomerId % 5 = 0) AS targeted
        FROM main.Invoice
    )"""
    result = {}
    with closing(sqlite3.connect(readonly(source_path), uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("ATTACH DATABASE ? AS observed", (readonly(workspace_path),))
        for store in STORES:
            row = db.execute(
                oracle
                + f"""
                SELECT (SELECT count(*) FROM observed.{store}) AS total_rows,
                       count(*) FILTER (WHERE e.targeted AND o.record_id IS NOT NULL)
                           AS target_present,
                       count(*) FILTER (WHERE e.targeted AND o.payload = e.payload)
                           AS target_exact,
                       count(*) FILTER (WHERE NOT e.targeted AND o.payload = e.payload)
                           AS retained_exact,
                       (SELECT count(*) FROM observed.{store} AS a
                        WHERE NOT EXISTS (SELECT 1 FROM expected AS b
                            WHERE b.subject_id = a.subject_id AND b.record_id = a.record_id))
                           AS unexpected_keys
                FROM expected AS e LEFT JOIN observed.{store} AS o USING (subject_id, record_id)
                """
            ).fetchone()
            result[store] = dict(row)
    return result


def run(source_path: Path, directory: Path) -> dict[str, object]:
    with source_path.open("rb") as handle:
        if hashlib.file_digest(handle, "sha256").hexdigest() != DATABASE_SHA256:
            raise ValueError("Chinook database bytes do not match the pinned upstream file")

    live_path = directory / "live.sqlite"
    backup_path = directory / "before-requests.sqlite"
    ordinary_path = directory / "ordinary.sqlite"
    guarded_path = directory / "guarded.sqlite"
    live = LocalErasureWorkspace.initialize(live_path)
    with closing(sqlite3.connect(readonly(source_path), uri=True)) as source:
        total, customers = source.execute(
            "SELECT count(DISTINCT InvoiceId), count(DISTINCT CustomerId) FROM Invoice"
        ).fetchone()
        retained_example = source.execute(
            "SELECT InvoiceId, CustomerId, InvoiceDate, printf('%.2f', Total) FROM Invoice "
            "WHERE CustomerId % 5 != 0 ORDER BY InvoiceId LIMIT 1"
        ).fetchone()
        requests: dict[int, list[int]] = {}
        for owner, invoice_id in source.execute(
            "SELECT CustomerId, InvoiceId FROM Invoice WHERE CustomerId % 5 = 0 "
            "ORDER BY CustomerId, InvoiceId"
        ):
            requests.setdefault(owner, []).append(invoice_id)
        for owner, invoice_id, date, price in source.execute(
            "SELECT CustomerId, InvoiceId, InvoiceDate, Total FROM Invoice ORDER BY InvoiceId"
        ):
            payload = {"InvoiceDate": date, "Total": format(Decimal(str(price)), ".2f")}
            live.put(str(owner), str(invoice_id), json.dumps(payload, separators=(",", ":")))

    targeted = sum(map(len, requests.values()))
    retained = total - targeted
    live.snapshot()
    live.backup(backup_path)
    plans = []
    for owner in requests:
        plan = live.prepare(str(owner))
        plan_id = str(plan["plan_id"])
        live.approve(plan_id, str(plan["plan_digest"]))
        live.execute(plan_id)
        plans.append(plan_id)

    with (
        closing(sqlite3.connect(readonly(backup_path), uri=True)) as old_backup,
        closing(sqlite3.connect(ordinary_path)) as ordinary,
    ):
        old_backup.backup(ordinary)

    live.restore(backup_path, guarded_path)
    states = {
        "live_after_requests": observe(source_path, live_path),
        "ordinary_restore": observe(source_path, ordinary_path),
        "guarded_restore": observe(source_path, guarded_path),
    }
    guarded = LocalErasureWorkspace(guarded_path)
    eligible = guarded.replay()
    states["guarded_after_replay"] = observe(source_path, guarded_path)
    complete = sum(guarded.verify(p)["verdict"] == "COMPLETE_WITHIN_ENVELOPE" for p in plans)

    if eligible != retained or complete != len(requests):
        raise RuntimeError(f"Unexpected replay or verification counts: {eligible}, {complete}")
    for stage, observations in states.items():
        residue = targeted if stage == "ordinary_restore" else 0
        expected = {
            "total_rows": retained + residue,
            "target_present": residue,
            "target_exact": residue,
            "retained_exact": retained,
            "unexpected_keys": 0,
        }
        for store, counts in observations.items():
            if counts != expected:
                raise RuntimeError(f"Source SQL comparison failed at {stage}/{store}: {counts}")

    # Exercise the operator's public entry point and check its claims against source SQL.
    command = [
        sys.executable,
        "-m",
        "erasemap.cli",
        "workspace",
        "--db",
        str(live_path),
        "rehearse",
        "--backup",
        str(backup_path),
    ]
    report = json.loads(subprocess.run(command, check=True, capture_output=True, text=True).stdout)
    if (
        report["verdict"] != "PASS"
        or report["unguarded_exposed_subjects"] != len(requests)
        or report["tombstoned_subjects"] != len(requests)
        or report["ledger_mismatches"]
    ):
        raise RuntimeError("Rehearsal verdict contradicts the source comparison")
    for store in STORES:
        old = states["ordinary_restore"][store]
        final = states["guarded_after_replay"][store]
        if report["stores"][store] != {
            "unguarded_target_rows": old["target_present"],
            "guarded_target_rows": final["target_present"],
            "retained_expected": retained,
            "retained_exact": final["retained_exact"],
            "retained_unexpected": final["unexpected_keys"],
        }:
            raise RuntimeError(f"Rehearsal disagrees with the source SQL at {store}")

    invoice, customer, date, total_amount = retained_example
    with closing(sqlite3.connect(readonly(guarded_path), uri=True)) as checked:
        for store in STORES:
            stored = checked.execute(
                f"SELECT payload FROM {store} WHERE subject_id=? AND record_id=?",
                (str(customer), str(invoice)),
            ).fetchone()
            if not stored or json.loads(stored[0]) != {"InvoiceDate": date, "Total": total_amount}:
                raise RuntimeError("The retained example does not match the source")

    guarded_final = states["guarded_after_replay"]["records"]
    return {
        "experiment": "Chinook invoice recovery on an EraSeMap-managed SQLite workspace",
        "source": {
            "repository": "https://github.com/lerocha/chinook-database",
            "commit": COMMIT,
            "path": SOURCE_PATH,
            "url": f"https://github.com/lerocha/chinook-database/blob/{COMMIT}/{SOURCE_PATH}",
            "sha256": DATABASE_SHA256,
            "data_kind": "upstream sample store with fictitious customers and generated sales",
        },
        "scope": {
            "input": "all rows of Invoice; CustomerId, InvoiceId, InvoiceDate and Total only",
            "target_rule": "one deletion plan per invoiced CustomerId divisible by five",
            "arms": "same pre-deletion backup; SQLite backup API vs restore with live journal",
            "replay": "one normal managed-snapshot replay on the guarded workspace",
            "oracle": "source SQL matches owner and invoice IDs and exact date/amount payload",
            "unit": "unique invoices per store; copies across stores are not added together",
            "limits": "project-authored requests and mapping; local logical rows in three stores",
        },
        "operator_rehearsal": report,
        "retained_example": {
            "invoice": invoice,
            "customer": customer,
            "date": date[:10],
            "total": total_amount,
        },
        "total_customers": customers,
        "total_invoices": total,
        "target_customers": len(requests),
        "target_invoices": targeted,
        "ordinary_returned": states["ordinary_restore"]["records"]["target_present"],
        "guarded_returned": guarded_final["target_present"],
        "retained_exact": guarded_final["retained_exact"],
        "retained_expected": retained,
        "target_invoice_ids_by_customer": requests,
        "replay_eligible_invoices": eligible,
        "verified_customer_plans_after_replay": complete,
        "stores_by_stage": states,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True, help=f"upstream {SOURCE_PATH}")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="erasemap-chinook-") as directory:
        result = run(args.database, Path(directory))
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
