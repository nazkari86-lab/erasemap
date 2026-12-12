"""Measure target counts across the frozen external replay."""

from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from run_external_cache_restore import (
    delete_targets,
    inspect,
    isolated_postgres,
    journal,
    load_workload,
    replay_sql,
    retained_oracle,
    run_experiment,
)

ARCHIVE = Path(__file__).resolve().parents[1] / "benchmark/results/external-cache-restore-v2"


def measure(trace: Path) -> dict:
    protocol = json.loads((ARCHIVE / "protocol.json").read_text())
    reference = json.loads((ARCHIVE / "cluster017.json").read_text())
    with trace.open("rb") as src:
        if hashlib.file_digest(src, "sha256").hexdigest() != protocol["holdout"]["input_sha256"]:
            raise ValueError("Wrong trace file")
    workload = load_workload(
        trace,
        offset=protocol["holdout"]["offset"],
        warmup=protocol["warmup"],
        replay=protocol["replay"],
        targets=protocol["targets"],
    )
    step = 1250
    checkpoints = list(range(0, len(workload.replay) + 1, step))
    assert checkpoints[-1] == len(workload.replay)
    modes = ["native", "restore_sweep", "guarded"]
    results: dict[str, list[int]] = {name: [] for name in modes}
    with TemporaryDirectory(dir="/tmp", prefix="era-curve-") as tmp:
        root = Path(tmp)
        with isolated_postgres(root) as pg:
            original = run_experiment(pg, root, workload)
            for mode in modes:
                database = "sample_" + mode
                pg.command("createdb", *pg.connection, database)
                pg.command(
                    "pg_restore",
                    *pg.connection,
                    "--exit-on-error",
                    "-d",
                    database,
                    str(root / "snapshot.dump"),
                )
                pg.sql(
                    database,
                    journal(workload.deleted) + ("" if mode == "native" else delete_targets()),
                )
                for n in checkpoints:
                    if n:
                        chunk = replace(workload, replay=workload.replay[n - step : n])
                        pg.sql(database, replay_sql(chunk, guarded=mode == "guarded"))
                    current = inspect(pg, database)
                    expected_hash = retained_oracle(
                        replace(workload, replay=workload.replay[:n]), replay=True
                    )
                    if current["primary_targets"] != current["derivative_targets"] or current[
                        "retained_sha256"
                    ] != dict.fromkeys(("records", "derivative"), expected_hash):
                        raise ValueError(f"Oracle mismatch in {mode} after {n} operations")
                    results[mode].append(current["primary_targets"])
                    if n in (0, checkpoints[-1]):
                        phase = "after_replay" if n else "after_restore"
                        assert current == original["restore_variants"][mode][phase]
                        assert current == reference["restore_variants"][mode][phase]
    return {
        "checkpoints": checkpoints,
        **results,
        "input_sha256": protocol["holdout"]["input_sha256"],
        "targets": len(workload.deleted),
        "trace": "cluster017",
        "scope": ("Local PostgreSQL; external request order, synthetic values. "
                  "Target cohort fixed for the entire replay."),
    }


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("trace", type=Path)
    print(json.dumps(measure(args.parse_args().trace), indent=2))
