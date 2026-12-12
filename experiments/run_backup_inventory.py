"""Compare two inventory-aware restore checks and directory enumeration on Chinook."""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from collections import Counter
from contextlib import closing
from decimal import Decimal
from pathlib import Path
from typing import Any

from erasemap.workspace import LocalErasureWorkspace

ROOT = Path(__file__).resolve().parents[1]
PROTOCOL = ROOT / "benchmark/backup-inventory-v1.json"
PROTOCOL_HASH = "436bcb18cb0b2f91e9e19b4ba3e6dd4b2d7bda19093612bfb81fac4c675c3d0c"
STORES = ("records", "projection", "managed_snapshot")
ARMS = ("erasemap", "sql_inventory", "sql_directory")
Invoice = tuple[str, str, str, str]


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_only(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path.absolute().as_uri() + "?mode=ro&immutable=1", uri=True)


def amount(value: object) -> str:
    return format(Decimal(str(value)), ".2f")


def source_rows(source: Path, limit: int) -> list[Invoice]:
    with closing(read_only(source)) as db:
        rows = db.execute(
            "SELECT CustomerId, InvoiceId, InvoiceDate, Total "
            "FROM Invoice ORDER BY InvoiceId LIMIT ?",
            (limit,),
        )
        return [
            (str(customer), str(invoice), str(date), amount(total))
            for customer, invoice, date, total in rows
        ]


def prepare(root: Path, source: Path, generations: dict[str, int]) -> tuple[Path, set[str]]:
    live = root / "live.sqlite"
    workspace = LocalErasureWorkspace.initialize(live)
    previous = 0
    invoices = source_rows(source, -1)
    for name, end in generations.items():
        for customer, invoice, date, total in invoices[previous:end]:
            payload = json.dumps({"InvoiceDate": date, "Total": total}, separators=(",", ":"))
            workspace.put(customer, invoice, payload)
        if workspace.snapshot() != end:
            raise RuntimeError("The generation does not contain the specified number of invoices")
        workspace.backup(root / f"{name}.sqlite")
        previous = end
    targets = {customer for customer, *_ in invoices if int(customer) % 5 == 0}
    for customer in sorted(targets):
        plan = workspace.prepare(customer)
        plan_id = str(plan["plan_id"])
        workspace.approve(plan_id, str(plan["plan_digest"]))
        workspace.execute(plan_id)
    return live, targets


def check_store_values(
    db: sqlite3.Connection, expected: set[Invoice], targets: set[str]
) -> dict[str, Any]:
    stores = {}
    for name in STORES:
        rows = db.execute(f"SELECT subject_id, record_id, payload FROM {name}")
        observed: set[Invoice] = set()
        remaining = 0
        for customer, invoice, payload in rows:
            values = json.loads(payload)
            observed.add((customer, invoice, values["InvoiceDate"], values["Total"]))
            remaining += customer in targets
        stores[name] = {
            "targets": remaining,
            "missing_or_changed": len(expected - observed),
            "unexpected": len(observed - expected),
            "exact": len(observed & expected),
        }
    return stores


def sql_recovery(
    archive: Path, expected_digest: str, retained: set[Invoice], targets: set[str]
) -> dict[str, Any]:
    """The operator knows the three tables and has the complete deletion list."""
    if not archive.is_file():
        return {"verdict": "UNVERIFIED"}
    with tempfile.TemporaryDirectory() as name:
        staged = Path(name) / "input.sqlite"
        shutil.copyfile(archive, staged)
        if digest(staged) != expected_digest:
            return {"verdict": "UNVERIFIED"}
        with closing(read_only(staged)) as old, closing(sqlite3.connect(":memory:")) as recovered:
            old.backup(recovered)
            if recovered.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                return {"verdict": "UNVERIFIED"}
            recovered.execute("CREATE TEMP TABLE excluded(id TEXT PRIMARY KEY)")
            recovered.executemany(
                "INSERT INTO excluded VALUES (?)", [(subject,) for subject in targets]
            )
            for table in STORES:
                recovered.execute(
                    f"DELETE FROM {table} WHERE subject_id IN (SELECT id FROM excluded)"
                )
            recovered.execute(
                "INSERT INTO records SELECT s.* FROM managed_snapshot s "
                "WHERE s.subject_id NOT IN (SELECT id FROM excluded) "
                "ON CONFLICT(subject_id, record_id) DO NOTHING"
            )
            recovered.execute(
                "INSERT INTO projection SELECT r.* FROM records r JOIN managed_snapshot s "
                "USING(subject_id,record_id) WHERE r.subject_id NOT IN (SELECT id FROM excluded) "
                "ON CONFLICT(subject_id,record_id) DO UPDATE SET "
                "payload=excluded.payload, revision=excluded.revision"
            )
            stores = check_store_values(recovered, retained, targets)
        success = all(
            s["targets"] == s["unexpected"] == s["missing_or_changed"] == 0 for s in stores.values()
        )
        return {"verdict": "PASS" if success else "FAIL", "stores": stores}


def sql_verdict(entries: list[dict[str, Any]]) -> str:
    verdicts = [entry["verdict"] for entry in entries]
    if "FAIL" in verdicts:
        return "FAIL"
    if not verdicts or "UNVERIFIED" in verdicts:
        return "UNVERIFIED"
    return "PASS"


def restored_era_rows(
    live: Path, archive: Path, retained: set[Invoice], targets: set[str]
) -> dict[str, Any]:
    # Independently inspect all output values of the public recovery path.
    # This check reads Chinook's expected records separately from the rehearsal report.
    with tempfile.TemporaryDirectory() as directory:
        recovered = Path(directory) / "restored.sqlite"
        LocalErasureWorkspace(live).restore(archive, recovered)
        LocalErasureWorkspace(recovered).replay()
        with closing(read_only(recovered)) as db:
            return check_store_values(db, retained, targets)


def run_product(live: Path, manifest: Path) -> dict[str, Any]:
    run = subprocess.run(
        [
            sys.executable,
            "-m",
            "erasemap.cli",
            "workspace",
            "--db",
            str(live),
            "rehearse",
            "--inventory",
            str(manifest),
        ],
        cwd=manifest.parent,
        env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
        capture_output=True,
        text=True,
        timeout=90,
    )
    if not run.stdout.strip():
        raise RuntimeError(
            f"No structured inventory decision (exit {run.returncode}): {run.stderr[:350]}"
        )
    result = json.loads(run.stdout)
    if (run.returncode == 0) != (result["verdict"] == "PASS"):
        raise RuntimeError("CLI exit status contradicts the printed decision")
    return result


def study(database: Path) -> dict[str, Any]:
    if digest(PROTOCOL) != PROTOCOL_HASH:
        raise ValueError("The protocol changed; use a new study identifier")
    config = json.loads(PROTOCOL.read_text())
    if digest(database) != config["database"]["sha256"]:
        raise ValueError("Wrong data source: this protocol requires the pinned upstream bytes")
    generations = config["database"]["generations"]
    names = list(generations)
    cases = []
    checks: dict[str, Any] = {}
    with tempfile.TemporaryDirectory(prefix="erasemap-inventory-study-") as temporary:
        root = Path(temporary)
        live, targets = prepare(root, database, generations)
        roster = [
            {"id": n, "path": n + ".sqlite", "sha256": digest(root / (n + ".sqlite"))}
            for n in names
        ]
        retained = {
            n: {row for row in source_rows(database, end) if row[0] not in targets}
            for n, end in generations.items()
        }
        counts = {
            n: {"total": end, "target": end - len(retained[n]), "retained": len(retained[n])}
            for n, end in generations.items()
        }
        source_checks = {
            n: restored_era_rows(live, root / (n + ".sqlite"), retained[n], targets) for n in names
        }
        for states in itertools.product(
            config["availability"]["states_per_generation"], repeat=len(names)
        ):
            condition = dict(zip(names, states, strict=True))
            with tempfile.TemporaryDirectory(dir=root) as name:
                case_dir = Path(name)
                manifest = case_dir / "roster.json"
                manifest.write_text(json.dumps({"backups": roster}))
                sql = {}
                for entry in roster:
                    label = entry["id"]
                    archive = case_dir / entry["path"]
                    if condition[label] != "missing":
                        shutil.copyfile(root / entry["path"], archive)
                        if condition[label] == "changed":
                            with archive.open("ab") as fp:
                                fp.write(b"x")
                    sql[label] = sql_recovery(archive, entry["sha256"], retained[label], targets)
                product = run_product(live, manifest)
                expected_files = {
                    n: "PASS" if condition[n] == "intact" else "UNVERIFIED" for n in names
                }
                observed_files = {b["id"]: b["verdict"] for b in product["backups"]}
                if len(states) != len(product["backups"]) or set(observed_files) != set(names):
                    raise RuntimeError(
                        "The product report omitted or duplicated a registered identifier"
                    )
                outcomes = {
                    "erasemap": product["verdict"],
                    "sql_inventory": sql_verdict(list(sql.values())),
                    "sql_directory": sql_verdict(
                        [sql[n] for n in names if condition[n] != "missing"]
                    ),
                }
                cases.append(
                    {
                        "state": condition,
                        "expected": "PASS"
                        if all(state == "intact" for state in states)
                        else "UNVERIFIED",
                        "verdict": outcomes,
                        "product_file_disagreements": [
                            n for n in names if observed_files[n] != expected_files[n]
                        ],
                        "sql_file_disagreements": [
                            n for n in names if sql[n]["verdict"] != expected_files[n]
                        ],
                    }
                )
                if all(state == "intact" for state in states):
                    checks = {
                        "erasemap": product,
                        "erasemap_source_row_check": source_checks,
                        "sql": sql,
                    }
    metrics = {}
    for arm in ARMS:
        metrics[arm] = {
            "matches": sum(case["verdict"][arm] == case["expected"] for case in cases),
            "false_pass": sum(
                case["verdict"][arm] == "PASS" and case["expected"] != "PASS" for case in cases
            ),
            "verdict_counts": dict(Counter(case["verdict"][arm] for case in cases)),
        }
    return {
        "study": config["study"],
        "protocol_sha256": PROTOCOL_HASH,
        "source_sha256": digest(database),
        "generations": counts,
        "target_customers": len(targets),
        "conditions": len(cases),
        "incomplete_conditions": sum(case["expected"] != "PASS" for case in cases),
        "summary": metrics,
        "complete_inventory_details": checks,
        "cases": cases,
        "interpretation": config["interpretation"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = json.dumps(study(args.database), indent=2, ensure_ascii=False) + "\n"
    if args.output:
        args.output.write_text(result, encoding="utf-8")
    else:
        sys.stdout.write(result)


if __name__ == "__main__":
    main()
