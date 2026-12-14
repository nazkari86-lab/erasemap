"""One isolated deletion, model restore and continuation audit on UCI HAR.

The public fixture, original snapshot and evaluation folds remain separate from
the mutable candidate. This is an engineering rehearsal, never a privacy certificate.
"""

from __future__ import annotations

import gzip
import json
import sqlite3
from collections.abc import Iterable
from contextlib import closing
from dataclasses import asdict, dataclass
from hashlib import sha256
from importlib.resources import files
from itertools import chain
from typing import Any

from erasemap.proof_bundle import commitment
from erasemap.ridge_state import (
    SCALE,
    ContinuationBasis,
    Matrix,
    Row,
    Rows,
    Statistics,
    gap,
    paired_probe,
)
from erasemap.temporal import (
    RSEProtocol,
    RSEVerdict,
    TemporalTransition,
    TransitionCoverage,
    TransitionObservation,
    evaluate_rse,
)

INPUT_DIGEST = "33737a628f572ab613ad67b8ac9ffed47d6dcb4aa838476495aea0a7e440ec16"
TRAIN = (1, 3, 5, 6, 7, 8, 11, 14, 15, 16, 17, 19, 21, 22, 23, 25, 26, 27, 28, 29)
HOLDOUT = (2, 4, 9, 10, 12, 13, 18, 20, 24)
UPDATE = 30
SCHEMA = "erasemap.continuation.v1"
FEATURES = 18
CLASSES = 6
ATOL = 1e-8
FAULTS = ("old", "balanced", "labels", "one")
RESULTS = ("old", "balanced", "labels", "one", "replay", "subtraction")


def schedule(start: int, length: int) -> tuple[int, ...]:
    if (
        type(start) is not int
        or start not in TRAIN
        or type(length) is not int
        or not 1 <= length <= 5
    ):
        raise ValueError("Unknown participant or deletion count")
    i = TRAIN.index(start)
    return (TRAIN + TRAIN)[i : i + length]


def summarize(rows: Iterable[Row]) -> Statistics:
    return Statistics.from_rows(rows, FEATURES, CLASSES)


@dataclass(frozen=True, slots=True)
class Cohort:
    people: dict[int, Rows]
    test: Rows
    update: Rows

    @classmethod
    def load(cls) -> Cohort:
        blob = gzip.decompress(files("erasemap").joinpath("har_v1.csv.gz").read_bytes())
        if sha256(blob).hexdigest() != INPUT_DIGEST:
            raise ValueError("UCI HAR fixture changed")
        by_id: dict[int, list[Row]] = {i: [] for i in (*TRAIN, UPDATE)}
        test: list[Row] = []
        for line in blob.splitlines():
            split, owner, *parts = line.split(b",")
            row = tuple(map(int, parts))
            if split == b"train" and int(owner) in by_id:
                by_id[int(owner)].append(row)
            elif split == b"test" and int(owner) in HOLDOUT:
                test.append(row)
            else:
                raise ValueError("Invalid subject split")
        return cls({k: tuple(by_id[k]) for k in TRAIN}, tuple(test), tuple(by_id[UPDATE]))


@dataclass(frozen=True, slots=True)
class Checkpoint:
    """Mutable-resume sufficient statistics, distinct from the inference weights."""

    state: Statistics
    served: Matrix
    excluded: frozenset[int]

    @classmethod
    def fit(cls, state: Statistics, excluded: frozenset[int] = frozenset()) -> Checkpoint:
        return cls(state, state.fit(), excluded)

    def erase(self, user: int, rows: Rows) -> Checkpoint:
        if user in self.excluded:
            return self
        if user not in TRAIN:
            raise ValueError("Out of scope")
        return Checkpoint.fit(
            self.state.combine(summarize(rows), subtract=True), self.excluded | {user}
        )


def store_replay(
    data: Cohort, deleted: tuple[int, ...], *, recovered_rows: list[tuple[int, Row]] | None = None
) -> tuple[Checkpoint, Checkpoint, Statistics, dict[str, int]]:
    """Persist, erase, restore, and erase again *from the restored data* in SQLite."""
    with (
        closing(sqlite3.connect(":memory:")) as db,
        closing(sqlite3.connect(":memory:")) as archive,
        closing(sqlite3.connect(":memory:")) as restored,
    ):
        db.execute("CREATE TABLE windows (id INTEGER PRIMARY KEY, owner INT, sample TEXT)")
        db.execute("CREATE INDEX people ON windows(owner)")
        db.execute("CREATE TABLE resume (payload TEXT)")
        db.executemany(
            "INSERT INTO windows(owner,sample) VALUES (?,?)",
            ((owner, json.dumps(row)) for owner, rows in data.people.items() for row in rows),
        )
        state = summarize(chain.from_iterable(data.people.values()))
        db.execute("INSERT INTO resume VALUES (?)", (json.dumps(state.values),))
        db.commit()
        db.backup(archive)
        retained = [
            (owner, row)
            for owner, rows in data.people.items()
            if owner not in deleted
            for row in rows
        ]

        def load_state(conn: sqlite3.Connection) -> Statistics:
            (saved,) = conn.execute("SELECT payload FROM resume").fetchone()
            return Statistics(tuple(tuple(r) for r in json.loads(saved)))

        def erase_copy(conn: sqlite3.Connection) -> Checkpoint:
            checkpoint = Checkpoint.fit(load_state(conn))
            for owner in deleted:
                personal = tuple(
                    tuple(json.loads(s))
                    for (s,) in conn.execute(
                        "SELECT sample FROM windows WHERE owner=? ORDER BY id", (owner,)
                    )
                )
                checkpoint = checkpoint.erase(owner, personal)
                conn.execute("DELETE FROM windows WHERE owner=?", (owner,))
                conn.execute("UPDATE resume SET payload=?", (json.dumps(checkpoint.state.values),))
            conn.commit()
            resulting = [
                (key, tuple(json.loads(s)))
                for key, s in conn.execute("SELECT owner,sample FROM windows ORDER BY id")
            ]
            (payload,) = conn.execute("SELECT payload FROM resume").fetchone()
            if resulting != retained or json.loads(payload) != [
                list(r) for r in checkpoint.state.values
            ]:
                raise ValueError("Source or resume replay differs")
            return checkpoint

        def targets(conn: sqlite3.Connection) -> int:
            return sum(
                conn.execute("SELECT count(*) FROM windows WHERE owner=?", (o,)).fetchone()[0]
                for o in deleted
            )

        before = targets(db)
        live = erase_copy(db)
        archive.backup(restored)
        archived = load_state(restored)
        if archived != state:
            raise ValueError("Archive did not preserve resume state")
        raw = targets(restored)
        replay = erase_copy(restored)
        counts = dict(
            before=before,
            after=targets(db),
            restored=raw,
            protected=targets(restored),
            retained=len(retained),
        )
        if before <= 0 or raw != before or counts["after"] or counts["protected"]:
            raise ValueError("Unexpected restore counts")
        if recovered_rows is not None:
            recovered_rows.extend(
                (owner, tuple(json.loads(sample)))
                for owner, sample in restored.execute(
                    "SELECT owner,sample FROM windows ORDER BY id"
                )
            )
        return live, replay, archived, counts


def predict(model: Matrix, test: Rows) -> tuple[int, ...]:
    columns = tuple(zip(*model, strict=True))

    def label(row: Row) -> int:
        scores = [
            col[0] + sum(col[i] * row[i] for i in range(1, FEATURES + 1)) / SCALE for col in columns
        ]
        return 1 + scores.index(max(scores))

    return tuple(map(label, test))


def differences(a: tuple[int, ...], b: tuple[int, ...]) -> int:
    return sum(x != y for x, y in zip(a, b, strict=True))


def progression(
    *, served_ok: bool, resumed_ok: bool | None, state_ok: bool, rows_ok: bool, restored: bool
) -> dict[str, Any]:
    """Evidence from a finite trace. No assumptions about unregistered transitions."""
    if any(type(v) is not bool for v in (served_ok, state_ok, rows_ok, restored)) or (
        resumed_ok is not None and type(resumed_ok) is not bool
    ):
        raise ValueError("Invalid evidence flag")
    restore = TemporalTransition("restore", frozenset({"live"}), frozenset({"loaded"}))
    update = TemporalTransition(
        "learn",
        frozenset({"loaded" if restored else "live"}),
        frozenset({"updated" if resumed_ok is not False else "different"}),
    )
    operations = (restore, update) if restored else (update,)
    coverage = TransitionCoverage(
        frozenset({"test"}),
        tuple(
            TransitionObservation(
                "check-" + op.id, "test", op.id, op is not update or resumed_ok is not None
            )
            for op in operations
        ),
    )
    initial = {"live"}
    if not served_ok or not rows_ok:
        initial.add("different")
    check = evaluate_rse(
        frozenset(initial), operations, coverage, RSEProtocol(SCHEMA, frozenset({"different"}))
    )
    if not state_ok or not rows_ok or not served_ok or resumed_ok is False:
        verdict = "DIFFERENT"
    elif check.verdict == RSEVerdict.RSE_VERIFIED:
        verdict = "MATCH_WITHIN_TEST"
    else:
        verdict = "UNVERIFIED"
    return {
        "status": verdict,
        "trace": check.verdict.value,
        "witness": list(check.shortest_witness) if check.shortest_witness is not None else None,
    }


class Study:
    """One public archive. New, independent SQL workspaces for each selected prefix."""

    def __init__(self) -> None:
        self.data = Cohort.load()
        self.original = summarize(chain.from_iterable(self.data.people.values()))
        self.update = summarize(self.data.update)
        self.truth = tuple(row[0] for row in self.data.test)
        self.predictions: dict[Matrix, tuple[int, ...]] = {}

    def labels(self, model: Matrix) -> tuple[int, ...]:
        if model not in self.predictions:
            self.predictions[model] = predict(model, self.data.test)
        return self.predictions[model]

    def run(
        self,
        start: int,
        length: int,
        *,
        with_weights: bool = False,
        basis: bool = True,
        recovered_rows: list[tuple[int, Row]] | None = None,
    ) -> dict[str, Any]:
        deleted = schedule(start, length)
        data = self.data
        live, replayed, archived, counts = store_replay(
            data, deleted, recovered_rows=recovered_rows
        )
        others = [owner for owner in TRAIN if owner not in deleted]
        kept = tuple(chain.from_iterable(data.people[o] for o in others))
        lost = tuple(chain.from_iterable(data.people[o] for o in deleted))
        # Fresh row-level recomputation, with no subtraction or saved aggregates.
        clean = summarize(kept)
        continued = summarize(chain(kept, data.update))
        fresh = clean.fit()
        future = continued.fit()
        now_pred = self.labels(fresh)
        after_pred = self.labels(future)
        fault_rows = data.people[others[0]]
        rotated = tuple((r[0] % CLASSES + 1, *r[1:]) for r in fault_rows)
        wrong_labels = clean.combine(summarize(fault_rows), subtract=True).combine(
            summarize(rotated)
        )
        k = min(len(kept), len(lost))
        balanced = summarize(chain(lost[:k], kept[k:]))
        candidates = {
            "old": Checkpoint(archived, fresh, frozenset()),
            "balanced": Checkpoint(balanced, fresh, frozenset()),
            "labels": Checkpoint(wrong_labels, fresh, frozenset()),
            "one": Checkpoint(clean.combine(summarize(lost[:1])), fresh, frozenset()),
            "replay": replayed,
            "subtraction": live,
        }
        comparisons = {}
        challenge = ContinuationBasis.build(clean) if basis else None
        for name, candidate in candidates.items():
            state = candidate.state
            step = state.combine(self.update)
            actual = step.fit()
            issued = self.labels(candidate.served)
            updated = self.labels(actual)
            pair = paired_probe(clean, state)
            now_gap = gap(fresh, candidate.served)
            next_gap = gap(future, actual)
            now_changes = differences(now_pred, issued)
            next_changes = differences(after_pred, updated)
            now_ok = now_gap <= ATOL and now_changes == 0
            next_ok = next_gap <= ATOL and next_changes == 0 and step == continued
            trace = progression(
                served_ok=now_ok,
                resumed_ok=(next_gap <= ATOL and next_changes == 0),
                state_ok=state == clean and step == continued,
                rows_ok=counts["protected" if name == "replay" else "after"] == 0,
                restored=name != "subtraction",
            )
            if trace["status"] == "MATCH_WITHIN_TEST" and (
                not next_ok
                or pair.status != "NO_SIGNAL"
                or candidate.excluded != frozenset(deleted)
            ):
                trace["status"] = "UNVERIFIED"
            comparisons[name] = {
                **trace,
                "n": state.count,
                "exact_state": state == clean,
                "exact_next_state": step == continued,
                "state_digest": state.digest,
                "next_digest": step.digest,
                "weight_gap": now_gap,
                "next_weight_gap": next_gap,
                "changed_labels": now_changes,
                "next_changed_labels": next_changes,
                "next_correct": len(self.truth) - differences(updated, self.truth),
                "pair": {**asdict(pair), "status": pair.status},
            }
            if challenge:
                observation = challenge.compare(state, ATOL)
                comparisons[name]["basis"] = observation
                if observation["failed"] and trace["status"] == "MATCH_WITHIN_TEST":
                    comparisons[name]["status"] = "UNVERIFIED"
        original = self.original.fit()
        initial_pred = self.labels(original)
        report: dict[str, Any] = {
            "schema": SCHEMA,
            "dataset_sha256": INPUT_DIGEST,
            "subject": "HAR-" + "-".join(map(str, deleted)),
            "deleted": list(deleted),
            "rows": counts,
            "update_rows": self.update.count,
            "test_windows": len(self.truth),
            "before": {
                "n": self.original.count,
                "correct": len(self.truth) - differences(initial_pred, self.truth),
                "changed_labels": differences(initial_pred, now_pred),
                "weight_gap": gap(original, fresh),
            },
            "clean": {
                "n": clean.count,
                "correct": len(self.truth) - differences(now_pred, self.truth),
                "digest": clean.digest,
            },
            "continued": {
                "n": continued.count,
                "correct": len(self.truth) - differences(after_pred, self.truth),
                "digest": continued.digest,
            },
            "comparisons": comparisons,
        }
        if challenge:
            report["extension"] = "basis-v2"
            report["forks"] = len(challenge.forks)
        if with_weights:
            report["clean"]["weights"] = fresh
            report["continued"]["weights"] = future
        report["evidence"] = commitment(
            {
                "schema": SCHEMA,
                "data": INPUT_DIGEST,
                "deleted": deleted,
                "rows": counts,
                "clean": clean.digest,
                "continued": continued.digest,
                "states": {
                    name: [entry["state_digest"], entry["next_digest"]]
                    for name, entry in comparisons.items()
                },
            }
        )
        return report
