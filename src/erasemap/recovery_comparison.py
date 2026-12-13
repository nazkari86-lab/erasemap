"""Shared recovery scenarios and verdicts for the benchmark and the live panel."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from erasemap.open_transfer import ControlCandidate, PhysicalOutcome, decide_physical_outcome

SCENARIOS = {
    "clean_copy": "COMPLETE",
    "old_copy": "INCOMPLETE",
    "working_derivative": "INCOMPLETE",
    "missing_copy": "UNVERIFIED",
}
SUBJECT = "experiment-1"
CONTROL = "preserved-value"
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


def sqlite_comparison() -> dict[str, object]:
    with TemporaryDirectory(prefix="erasemap-comparison-") as directory:
        root = Path(directory)
        rows = []
        for scenario in SCENARIOS:
            work = root / scenario
            work.mkdir()
            rows.append(outcome("sqlite", scenario, sqlite_case(work, scenario)))
    return {"scope": "synthetic SQLite records", "trials": rows}
