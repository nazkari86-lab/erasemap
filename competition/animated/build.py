"""Build the editable Russian defense from the committed EraSeMap evidence."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any

from core_scenes import method, verdicts, workspace
from curve_scenes import paired_curve, replay_curve
from deck import Deck
from findings import closing, invoices, preservation
from opening import cover, rehearsal, timeline
from validation_scenes import false_completions, file_rebuild, sqlite_recovery

REPO = Path(__file__).resolve().parents[2]


def read_json(relative_path: str) -> Any:
    return json.loads((REPO / relative_path).read_text(encoding="utf-8"))


def postgres_evidence() -> dict[str, Any]:
    path = "benchmark/results/external-cache-restore-v2"
    protocol = read_json(f"{path}/protocol.json")
    result = read_json(f"{path}/cluster017.json")
    assert result["input_sha256"] == protocol["holdout"]["input_sha256"]
    assert result["with_missing_replay_evidence"] == "UNVERIFIED"
    assert result["parameters"]["targets"] == protocol["targets"]
    curve = read_json(f"{path}/replay-curve.json")
    assert curve["input_sha256"] == result["input_sha256"]
    assert result["trace"]["replayable_targets"] == curve["targets"] == 32
    for name in ("native", "restore_sweep", "guarded"):
        run = result["restore_variants"][name]
        for key, i in (("after_restore", 0), ("after_replay", -1)):
            assert run[key]["primary_targets"] == run[key]["derivative_targets"] == curve[name][i]
    return curve


def transfer_evidence() -> dict[str, int]:
    archive = REPO / "outputs/open-transfer-v1/trials.jsonl"
    records = [json.loads(line) for line in archive.read_text(encoding="utf-8").splitlines()]
    truth = Counter(row["truth"] for row in records)
    assert truth == {"INCOMPLETE": 30, "UNVERIFIED": 15, "COMPLETE": 15}
    failures = [row for row in records if row["truth"] == "INCOMPLETE"]
    return {
        "incomplete_trials": len(failures),
        "complete_trials": truth["COMPLETE"],
        "total_trials": len(records),
        "false_erasemap": sum(row["erasemap_verdict"] == "COMPLETE" for row in failures),
        "false_typed": sum(row["typed_complete"] for row in failures),
        "false_native": sum(row["native_complete"] for row in failures),
        "coverage_unverified": sum(
            row["truth"] == "UNVERIFIED" and row["erasemap_verdict"] == "UNVERIFIED"
            for row in records
        ),
    }


def sqlite_evidence() -> dict[str, int]:
    evidence = {}
    residual = 0
    for seed, suffix in ((42, "v1"), (20261126, "seed20261126")):
        outcome = read_json(f"benchmark/results/gdprbench-workspace-bound-{suffix}.json")
        recovery = outcome["offline_recovery"]
        assert recovery["earlier_signed_journal_rejected"] and recovery["modified_backup_rejected"]
        assert recovery["proofs"]["complete_verdicts_with_target_residue"] == 0
        counts = recovery["after_replay"]
        retained = counts["records"]["retained_rows_exact"]
        for row in counts.values():
            assert row["retained_rows_expected"] == row["retained_rows_exact"] == retained
            assert row["unexpected_rows"] == 0
            residual += row["target_rows_present"]
        verdicts = recovery["proofs"]["verdicts"]
        verified = verdicts["COMPLETE_WITHIN_ENVELOPE"]
        plain = outcome["full_file_restore"]["raw_sqlite_backup_copy"]["physical_rows"]
        assert all(row["target_rows_present"] == verified for row in plain.values())
        evidence[f"sqlite_plans_{seed}"] = verified
        evidence[f"sqlite_retained_{seed}"] = retained
    residue_report = (REPO / "docs/SQLITE_STANDALONE_REBUILD_REPORT.md").read_text(encoding="utf-8")
    lines = (
        "| New backup | 1 | 0 |",
        "| Recovery using the live ledger | 1 | 0 |",
        "| Offline recovery using a signed backup binding | 1 | 0 |",
    )
    assert all(line in residue_report for line in lines)
    return {
        **evidence,
        "sqlite_residual": residual,
        "raw_marker_before": 1,
        "raw_marker_after": 0,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    postgres = postgres_evidence()
    case = read_json("benchmark/results/chinook-recovery.json")
    deck = Deck()
    evidence = {**transfer_evidence(), **sqlite_evidence()}
    cover(deck)
    timeline(deck)
    method(deck)
    workspace(deck)
    rehearsal(deck)
    invoices(deck, case)
    preservation(deck, case)
    verdicts(deck)
    false_completions(deck, evidence)
    replay_curve(deck, postgres)
    paired_curve(deck, read_json("outputs/measured-multiservice-v1/result.json"))
    sqlite_recovery(deck, evidence)
    file_rebuild(deck, evidence)
    closing(deck, case)
    assert len(deck.slides) == 14
    args.output.parent.mkdir(parents=True, exist_ok=True)
    deck.write(args.output)
    print(args.output)


if __name__ == "__main__":
    main()
