"""One isolated, real SQLite + Qdrant + ridge deletion & recovery. No production writes."""

import argparse
import io
import json
import sqlite3
from contextlib import closing
from itertools import chain
from pathlib import Path
from tempfile import TemporaryDirectory

from erasemap.continuation import INPUT_DIGEST, TRAIN, Checkpoint, Study, differences, summarize
from erasemap.live_audit_panel import AuditPanel
from erasemap.live_stores import Store, execute, prepare
from erasemap.ridge_state import Statistics
from erasemap.sqlite_copy_audit import compare_sqlite_copy
from scripts.qdrant_container import IMAGE, _docker, call, qdrant_container

SUBJECT = "1"
RESULT = Path("benchmark/results/connected.json")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def inventory(url, name, expected):
    """Check all identifiers, vectors and payloads, including unrelated owners."""
    points = {}
    page = {"limit": 256, "with_payload": True, "with_vector": True}
    while True:
        result = call(url, f"/collections/{name}/points/scroll", method="POST", payload=page)[
            "result"
        ]
        for p in result["points"]:
            require(p["id"] not in points, "Repeated point")
            points[p["id"]] = (p["payload"], p["vector"])
        if result["next_page_offset"] is None:
            break
        page["offset"] = result["next_page_offset"]
    require(
        points == {key: ({"owner": owner}, list(data[1:])) for key, owner, data in expected},
        "Incomplete point inventory or wrong content",
    )
    return sum(payload["owner"] == SUBJECT for payload, _ in points.values())


def store(path):
    return Store("har", "sqlite", str(path), "windows", "owner", "", True, "HAR", ("sample",))


def run_in(root, url):
    study = Study()
    rows = [(p, x) for p in TRAIN for x in study.data.people[p]]
    items = [(i, str(p), x) for i, (p, x) in enumerate(rows, start=1)]
    kept = [r for r in items if r[1] != SUBJECT]
    ids = [i for i, owner, _ in items if owner == SUBJECT]
    clean = summarize(row for _, _, row in kept)
    truth = summarize(chain((row for _, _, row in kept), study.data.update))
    live, copy = root / "live.db", root / "old.db"
    for path in (live, copy):
        path.touch(mode=0o600, exist_ok=False)
    with closing(sqlite3.connect(live)) as db, closing(sqlite3.connect(copy)) as old:
        db.execute("CREATE TABLE windows (id INTEGER PRIMARY KEY, owner TEXT, sample TEXT)")
        db.executemany(
            "INSERT INTO windows VALUES(?,?,?)", ((i, p, json.dumps(x)) for i, p, x in items)
        )
        db.commit()
        db.backup(old)
    weights = root / "resume.json"
    with weights.open("x") as f:
        weights.chmod(0o600)
        json.dump(study.original.values, f)
    name = "windows"
    head = "/collections/" + name
    call(
        url,
        head,
        method="PUT",
        payload={"vectors": {"size": len(rows[0][1]) - 1, "distance": "Dot"}},
    )
    call(
        url,
        head + "/index?wait=true",
        method="PUT",
        payload={"field_name": "owner", "field_schema": "keyword"},
    )
    for start in range(0, len(items), 256):
        call(
            url,
            head + "/points?wait=true",
            method="PUT",
            payload={
                "points": [
                    dict(id=i, vector=x[1:], payload=dict(owner=p))
                    for i, p, x in items[start : start + 256]
                ]
            },
        )
    panel = AuditPanel(None)
    panel.connect_qdrant(
        dict(
            url=url,
            key="",
            collection=name,
            field="owner",
            subject_type="keyword",
            restored="",
            vectors="yes",
            fields="",
        )
    )
    snap = call(url, head + "/snapshots?wait=true", method="POST")["result"]["name"]
    blob = call(url, head + "/snapshots/" + snap)
    sql, vectors, model = [], [], []

    def erase(path, collection):
        with closing(sqlite3.connect(path)) as db:
            source = [
                (i, p, tuple(json.loads(x)))
                for i, p, x in db.execute("SELECT * FROM windows ORDER BY id")
            ]
        require(source == items, "Source mismatch")
        target = [x for _, p, x in source if p == SUBJECT]
        vectors.append(inventory(url, collection, items))
        before = prepare((store(path),), SUBJECT)
        sql.append(before["stores"][0]["count"])
        result = execute((store(path),), SUBJECT, before["plan_digest"])
        require(result["changes"] == [{"name": "har", "deleted": len(target)}], "SQL change")
        sql.append(result["after"]["stores"][0]["count"])
        with closing(sqlite3.connect(path)) as db:
            require(
                [
                    (i, p, tuple(json.loads(x)))
                    for i, p, x in db.execute("SELECT * FROM windows ORDER BY id")
                ]
                == kept,
                "Retained data",
            )
        # Only a collection generated inside this one disposable instance is writable.
        call(
            url,
            f"/collections/{collection}/points/delete?wait=true",
            method="POST",
            payload={"points": ids},
        )
        vectors.append(inventory(url, collection, kept))
        previous = Statistics(tuple(tuple(row) for row in json.loads(weights.read_text())))
        state = Checkpoint.fit(previous).erase(int(SUBJECT), tuple(target))
        require(state.state == clean, "Checkpoint mismatch")
        for candidate in (Checkpoint(previous, state.served, frozenset()), state):
            future = candidate.state.combine(study.update)
            model.append(
                {
                    "now": differences(study.labels(candidate.served), study.labels(clean.fit())),
                    "next": differences(study.labels(future.fit()), study.labels(truth.fit())),
                    "exact_next_state": future == truth,
                }
            )

    erase(live, name)
    with copy.open("rb") as stream:
        check = compare_sqlite_copy(store(live), SUBJECT, stream)
    require(check["returned_count"] == len(ids), "Archive comparison")
    restored = panel.restore_qdrant(SUBJECT, io.BytesIO(blob), len(blob))
    require(restored["live_stable"] and restored["returned_count"] == len(ids), "Snapshot")
    with (
        closing(sqlite3.connect(copy)) as old,
        closing(sqlite3.connect(root / "scratch.db")) as temp,
    ):
        old.backup(temp)
    erase(root / "scratch.db", restored["recovery"]["collection"])
    require(inventory(url, name, kept) == 0, "Live collection drift")
    require(
        sql == vectors == [347, 0, 347, 0]
        and model[:2] == model[2:]
        and model[0] == dict(now=0, next=50, exact_next_state=False)
        and model[1] == dict(now=0, next=0, exact_next_state=True),
        "Unexpected trajectory",
    )
    return dict(
        fixture=INPUT_DIGEST,
        image=IMAGE,
        owner=1,
        sqlite=sql,
        qdrant=vectors,
        retained=len(kept),
        test_size=len(study.data.test),
        stale=model[0],
        repaired=model[1],
        repeat_after_recovery=True,
    )


def run():
    names = []
    with TemporaryDirectory(prefix="erasemap-check-") as tmp:
        root = Path(tmp)
        with qdrant_container(identity=names) as url:
            result = run_in(root, url)
    require(
        not root.exists()
        and len(names) == 1
        and not _docker("ps", "-aq", "--filter", f"name=^/{names[0]}$"),
        "Test assets not released",
    )
    return dict(**result, temporary_tree_removed=True, container_removed=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--check", action="store_true")
    args = cli.parse_args()
    report = run()
    if args.check:
        require(report == json.loads(RESULT.read_text()), "Result mismatch")
    else:
        with RESULT.open("x") as out:
            json.dump(report, out, indent=2)
            out.write("\n")
    print(report)
