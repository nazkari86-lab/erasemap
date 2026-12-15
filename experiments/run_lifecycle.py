"""Paired local HAR deletion, restore, replay and finite continuation timings."""

from __future__ import annotations

import argparse
import json
import platform
import sqlite3
from contextlib import closing
from functools import reduce
from hashlib import sha256
from itertools import chain, permutations
from pathlib import Path
from statistics import median
from time import perf_counter_ns as clock

from erasemap.continuation import (
    ATOL,
    INPUT_DIGEST,
    TRAIN,
    UPDATE,
    Checkpoint,
    Study,
    differences,
    predict,
    summarize,
)
from erasemap.ridge_state import ContinuationBasis, Statistics, gap, paired_probe
from experiments.run_continuation import BASE, compare, read_json

SUBJECT = 1
METHODS = ("subtract", "cached", "fresh")
ORDERS = tuple(permutations(METHODS))
PHASES = ("delete", "refresh", "checks")
METRICS = (
    *(f"{stage}_{phase}" for stage in ("live", "replay") for phase in PHASES),
    "restore",
    "restore_check",
    "practical",
    "refits",
    "verification",
    "end_to_end",
)


def read_state(db):
    [(payload,)] = db.execute("SELECT payload FROM resume")
    return Statistics(tuple(map(tuple, json.loads(payload))))


def check_rows(db, expected):
    rows = db.execute("SELECT id,owner,sample FROM windows ORDER BY id").fetchall()
    if rows != expected:
        raise ValueError("SQLite rows differ from fixture")
    return db.execute("SELECT count(*) FROM windows WHERE owner=?", (SUBJECT,)).fetchone()[0]


class Workload:
    def __init__(self, archive):
        self.study = Study()
        people = self.study.data.people
        self.kept = tuple(row for p in TRAIN if p != SUBJECT for row in people[p])
        records = ((p, json.dumps(row)) for p in TRAIN for row in people[p])
        self.rows = [(i, p, sample) for i, (p, sample) in enumerate(records, 1)]
        self.retained = [row for row in self.rows if row[1] != SUBJECT]
        archive.execute("CREATE TABLE windows (id INTEGER PRIMARY KEY, owner INT, sample TEXT)")
        archive.execute("CREATE INDEX people ON windows(owner)")
        archive.execute("CREATE TABLE resume (payload TEXT)")
        archive.executemany("INSERT INTO windows VALUES (?,?,?)", self.rows)
        archive.execute("INSERT INTO resume VALUES (?)", (json.dumps(self.study.original.values),))
        archive.commit()
        self.targets = check_rows(archive, self.rows)
        if (len(self.rows), self.targets, len(self.kept)) != (6969, 347, 6622):
            raise ValueError("Unexpected HAR cohort")
        self.archive = archive
        start = clock()
        self.blocks = {p: summarize(people[p]) for p in TRAIN}
        self.cache_build_ns = clock() - start

    def erase(self, db, method, stage, ns):
        start = clock()
        if method == "subtract":
            original = Checkpoint.fit(read_state(db))
            removed = tuple(
                tuple(json.loads(s))
                for (s,) in db.execute(
                    "SELECT sample FROM windows WHERE owner=? ORDER BY id", (SUBJECT,)
                )
            )
        before_delete = clock()
        count = db.execute("DELETE FROM windows WHERE owner=?", (SUBJECT,)).rowcount
        after_delete = clock()
        if method == "subtract":
            result = original.erase(SUBJECT, removed)
        elif method == "cached":
            blocks = (self.blocks[p] for p in TRAIN if p != SUBJECT)
            result = Checkpoint.fit(reduce(Statistics.combine, blocks), frozenset({SUBJECT}))
        elif method == "fresh":
            samples = db.execute("SELECT sample FROM windows ORDER BY id")
            state = summarize(tuple(json.loads(s)) for (s,) in samples)
            result = Checkpoint.fit(state, frozenset({SUBJECT}))
        else:
            raise ValueError("Unknown refresh method")
        db.execute("UPDATE resume SET payload=?", (json.dumps(result.state.values),))
        db.commit()
        written = clock()
        remaining = check_rows(db, self.retained)
        saved = read_state(db)
        if (
            count != self.targets
            or remaining
            or saved != result.state
            or saved.count != len(self.kept)
            or result.excluded != {SUBJECT}
            or gap(saved.fit(), result.served) > ATOL
        ):
            raise ValueError("Deletion or checkpoint readback failed")
        ns[f"{stage}_delete"] = after_delete - before_delete
        ns[f"{stage}_refresh"] = (before_delete - start) + (written - after_delete)
        ns[f"{stage}_checks"] = clock() - written
        return Checkpoint(saved, result.served, result.excluded), remaining

    def trial(self, method):
        ns = {}
        with (
            closing(sqlite3.connect(":memory:")) as db,
            closing(sqlite3.connect(":memory:")) as restored,
        ):
            self.archive.backup(db)
            start = clock()
            live, after = self.erase(db, method, "live", ns)
            before_restore = clock()
            self.archive.backup(restored)
            loaded = clock()
            raw = check_rows(restored, self.rows)
            if raw != self.targets or read_state(restored) != self.study.original:
                raise ValueError("Restore did not reproduce the original checkpoint")
            ns["restore"] = loaded - before_restore
            ns["restore_check"] = clock() - loaded
            replay, protected = self.erase(restored, method, "replay", ns)
            checked = clock()
            now = Checkpoint.fit(summarize(self.kept))
            future = Checkpoint.fit(summarize(chain(self.kept, self.study.data.update)))
            fitted = clock()
            audit = verify(self.study, now, future, live, replay)
            end = clock()
        ns.update(
            practical=checked - start,
            refits=fitted - checked,
            verification=end - fitted,
            end_to_end=end - start,
        )
        return ns, dict(
            rows=dict(
                before=self.targets,
                after=after,
                restored=raw,
                protected=protected,
                retained=len(self.kept),
            ),
            update_rows=len(self.study.data.update),
            test_windows=len(self.study.data.test),
            clean=now.state.digest,
            continued=future.state.digest,
            **audit,
        )


def verify(study, now, future, live, replay):
    test = study.data.test
    labels = predict(now.served, test)
    later = predict(future.served, test)
    basis = ContinuationBasis.build(now.state)
    if (len(basis.forks), len(test), study.update.count) != (20, 2947, 383):
        raise ValueError("Unexpected comparison scope")
    evidence = {"forks": len(basis.forks)}
    for name, candidate in (("live", live), ("replay", replay)):
        step = candidate.state.combine(study.update)
        model = step.fit()
        pair = paired_probe(now.state, candidate.state)
        probes = basis.compare(candidate.state, ATOL)
        current_gap = gap(now.served, candidate.served)
        next_gap = gap(future.served, model)
        changes = differences(labels, predict(candidate.served, test))
        next_changes = differences(later, predict(model, test))
        if (
            candidate.state != now.state
            or step != future.state
            or max(current_gap, next_gap) > ATOL
            or changes
            or next_changes
            or pair.status != "NO_SIGNAL"
            or probes["failed"]
        ):
            raise ValueError(f"{name} differs from fresh references")
        evidence[name] = dict(
            exact_state=candidate.state == now.state,
            exact_next_state=step == future.state,
            weight_gap=current_gap,
            next_weight_gap=next_gap,
            changed_labels=changes,
            next_changed_labels=next_changes,
            pair=pair.status,
            basis=probes,
        )
    return evidence


def summarize_times(trials):
    by_method = {method: [] for method in METHODS}
    for order, trial in zip(ORDERS, trials, strict=True):
        compare(list(order), trial["order"])
        if set(trial["ns"]) != set(METHODS):
            raise ValueError("Incomplete round")
        for method, ns in trial["ns"].items():
            if set(ns) != set(METRICS) or any(type(t) is not int or t <= 0 for t in ns.values()):
                raise ValueError("Invalid timing")
            parts = sum(ns[k] for k in METRICS if k not in ("practical", "end_to_end"))
            if (
                ns["end_to_end"] != ns["practical"] + ns["refits"] + ns["verification"]
                or parts > ns["end_to_end"]
            ):
                raise ValueError("Inconsistent timing")
            both = {key: ns[f"live_{key}"] + ns[f"replay_{key}"] for key in PHASES}
            by_method[method].append({**ns, **both, "audit": ns["refits"] + ns["verification"]})
    summary = {}
    for method, records in by_method.items():
        summary[method] = {}
        for key in records[0]:
            values = [r[key] for r in records]
            summary[method][key] = dict(median=median(values), min=min(values), max=max(values))
    return summary


def inputs():
    return dict(
        schema="erasemap.lifecycle.v1",
        fixture_sha256=INPUT_DIGEST,
        protocol_sha256=sha256((BASE / "lifecycle.txt").read_bytes()).hexdigest(),
        runner_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
        modules_sha256={
            name: sha256((BASE.parent / "src/erasemap" / name).read_bytes()).hexdigest()
            for name in ("continuation.py", "ridge_state.py")
        },
        subject=SUBJECT,
        update=UPDATE,
        atol=ATOL,
    )


def run():
    trials = []
    outcome = None
    with closing(sqlite3.connect(":memory:")) as archive:
        workload = Workload(archive)
        for order in ORDERS:
            times = {}
            for method in order:
                times[method], result = workload.trial(method)
                if outcome is None:
                    outcome = result
                compare(outcome, result)
            trials.append(dict(order=list(order), ns=times))
    return dict(
        inputs=inputs(),
        environment=dict(
            python=platform.python_version(),
            sqlite=sqlite3.sqlite_version,
            os=platform.system(),
            machine=platform.machine(),
        ),
        cache_build_ns=workload.cache_build_ns,
        runs_per_method=len(trials),
        trials=trials,
        summary_ns=summarize_times(trials),
        common_outcome=outcome,
    )


def check(report):
    compare(inputs(), report["inputs"])
    compare(len(ORDERS), report["runs_per_method"])
    compare(summarize_times(report["trials"]), report["summary_ns"])
    if type(report["cache_build_ns"]) is not int or report["cache_build_ns"] <= 0:
        raise ValueError("Invalid cache build time")
    with closing(sqlite3.connect(":memory:")) as archive:
        workload = Workload(archive)
        for method in METHODS:
            _, outcome = workload.trial(method)
            compare(outcome, report["common_outcome"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--write", type=Path)
    group.add_argument("--check", type=Path)
    args = parser.parse_args()
    if args.check:
        check(read_json(args.check))
        print("Summaries and one local replay per method matched. Timings unauthenticated.")
        return
    if args.write.exists():
        parser.error("Choose a new result path")
    report = run()
    with args.write.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2, allow_nan=False)
        stream.write("\n")
    for method, summary in report["summary_ns"].items():
        print(method, "end-to-end ns", summary["end_to_end"])


if __name__ == "__main__":
    main()
