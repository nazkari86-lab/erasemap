"""Create fresh SQLite cases from a synthetic specification chosen by the evaluator."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from erasemap.workspace import LocalErasureWorkspace


def save(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def make_case(root, case, include_operator):
    directory = root / case["id"]
    directory.mkdir()
    live = directory / "live.sqlite3"
    workspace = LocalErasureWorkspace.initialize(live)
    rows = case["rows"]
    targets = case["delete"]
    if not rows or not targets:
        raise ValueError("Each case needs synthetic rows and at least one deletion.")
    for row in rows:
        workspace.put(row["subject"], row["record"], row["text"])
    workspace.snapshot()

    inventory = []
    faults = []
    for index, archive in enumerate(case["archives"], start=1):
        path = directory / f"archive-{index}.sqlite3"
        workspace.backup(path)
        inventory.append(
            {
                "id": path.name,
                "path": path.name,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            }
        )
        faults.append((path, archive))
    plan_ids = {}
    for subject in targets:
        plan = workspace.prepare(subject)
        workspace.execute(plan["plan_id"], confirmed_digest=plan["plan_digest"])
        plan_ids[subject] = plan["plan_id"]
    if include_operator:
        save(directory / "operator-plans.json", plan_ids)
    for path, kind in faults:
        if kind == "missing":
            path.unlink()
        elif kind == "changed":
            with path.open("ab") as stream:
                stream.write(b"synthetic inventory mismatch")
        elif kind != "intact":
            raise ValueError("Archive kind must be intact, missing or changed.")
    save(directory / "inventory.json", {"backups": inventory})
    return {
        "id": case["id"],
        "live": f"{case['id']}/live.sqlite3",
        "inventory": f"{case['id']}/inventory.json",
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("spec", type=Path)
    parser.add_argument("new_output", type=Path)
    parser.add_argument("--operator", action="store_true", help="export executed plan IDs")
    args = parser.parse_args()
    cases = json.loads(args.spec.read_text(encoding="utf-8"))["cases"]
    if not cases or any(
        not item["id"].isascii() or not item["id"].isalnum() or not item["archives"]
        for item in cases
    ):
        raise ValueError("Provide cases with alphanumeric IDs and at least one archive.")
    args.new_output.mkdir()
    suite = [make_case(args.new_output, case, args.operator) for case in cases]
    save(args.new_output / "suite.json", {"cases": suite})


if __name__ == "__main__":
    main()
