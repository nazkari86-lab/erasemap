"""Warm SQLite, exact scores, one prebound reader per prefix. No network."""

import argparse
import json
import platform
import sqlite3
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

import numpy as np

from erasemap.bounded import _pin
from erasemap.robust import _dot, _vector
from erasemap.target_store import TargetStore
from experiments.read_budget import centers, design, read_json
from scripts.audit_bank77 import require
from scripts.verify77 import load

MODES = ("batch", "radius", "project", "resident")


def run(features, host, reference=None):
    with np.load(features, allow_pickle=False) as values:
        data = values["bank"]
    digest = sha256(data.tobytes()).hexdigest()
    ref = read_json(host + ".json") if reference is None else json.loads(reference.read_bytes())
    require(ref["platform"] == host and len(ref["trials"]) == 3, "Wrong series")
    require(
        data.shape == (13083, 768) and data.dtype == np.int16 and digest == ref["features"],
        "Wrong features",
    )
    bank = data.astype(np.int64)
    train, queries = bank[:10003], bank[10003:]
    labels = np.asarray(load("source.json")["train_labels"])
    out = dict(
        host=host,
        features=digest,
        python=platform.python_version(),
        sqlite=sqlite3.sqlite_version,
        machine=platform.machine(),
        os=platform.system(),
        modes=MODES,
        trials=[],
    )
    with TemporaryDirectory() as folder:
        for t in range(3):
            dropped, writes, requests = design(t)

            trial = ref["trials"][t]
            require(trial["removed"] == dropped and trial["writes"] == writes, "Unexpected draw")

            def aggregate(excluded, dropped=dropped):
                keep = np.ones(len(labels), dtype=bool)
                if excluded:
                    keep[dropped] = False
                sums = np.zeros((77, 768), dtype=np.int64)
                np.add.at(sums, labels[keep], train[keep])
                return centers(sums)

            current = aggregate(False).tolist()
            target = aggregate(True)
            clean = tuple(map(tuple, target.tolist()))
            truth = queries @ target.T
            answers = np.argsort(-truth, kind="stable")[:, :5]
            path = Path(folder) / f"{t}.sqlite"
            started = perf_counter_ns()
            store = TargetStore.create(path, current, clean)
            build = perf_counter_ns() - started
            trace = []
            prior = {r[0]: r for r in ref["trials"][t]["records"]}
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                db.execute("BEGIN")
                for cut, idx in enumerate(writes[:-1], 1):
                    current[idx] = clean[idx]
                    started = perf_counter_ns()
                    snap = store.manifest.bind(current)
                    setup = perf_counter_ns() - started
                    pins = {p.index: p.clean for p in snap.pending}
                    select = (
                        "SELECT id,coords FROM vectors WHERE id IN ("
                        + ",".join("?" for _ in pins)
                        + ")"
                    )
                    packed = tuple(pins)

                    def evaluate(
                        mode,
                        q,
                        snap=snap,
                        pins=pins,
                        select=select,
                        packed=packed,
                        clean=clean,
                        db=db,
                    ):
                        count = volume = 0

                        def decode(j, raw):
                            nonlocal count, volume
                            count += 1
                            volume += len(raw)
                            row = _vector(json.loads(raw), 768)
                            require(_pin(row) == pins[j], "Wrong row")
                            return row

                        def fetch(j):
                            raw = db.execute(
                                "SELECT coords FROM vectors WHERE id=?", (j,)
                            ).fetchone()[0]
                            return decode(j, raw)

                        if mode in ("radius", "project"):
                            order, _ = snap.query(q, fetch, project=mode == "project")
                        else:
                            q = _vector(q, 768)
                            if mode == "batch":
                                rows = list(snap.rows)
                                for j, raw in db.execute(select, packed):
                                    rows[j] = decode(j, raw)
                                require(count == len(pins), "Missing base")
                            else:
                                rows = clean
                            order = sorted((-_dot(q, v), j) for j, v in enumerate(rows))[:5]
                        return order, count, volume

                    ids = [i for i, c in requests if c == cut]
                    for mode in MODES:
                        evaluate(mode, queries[ids[0]].tolist())
                    for pos, i in enumerate(ids):
                        q = queries[i].tolist()
                        goal = [(-int(truth[i, j]), int(j)) for j in answers[i]]
                        samples = {}
                        rotation = (t + cut + pos) % len(MODES)
                        for mode in MODES[rotation:] + MODES[:rotation]:
                            start = perf_counter_ns()
                            order, count, volume = evaluate(mode, q)
                            ns = perf_counter_ns() - start
                            require(order == goal, "Top-five mismatch")
                            samples[mode] = [ns, count, volume]
                        require(
                            [samples[m][1] for m in MODES] == [77 - cut, *prior[i][-2:], 0],
                            "Read drift",
                        )
                        trace.append(
                            [i, cut, setup if not pos else 0, *[samples[m] for m in MODES]]
                        )
            out["trials"].append(dict(build_ns=build, db_bytes=path.stat().st_size, records=trace))
            print("done", t, len(trace), flush=True)
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("features", type=Path)
    parser.add_argument("host", choices=["mac", "linux"])
    parser.add_argument("output", type=Path)
    parser.add_argument("--reference", type=Path)
    args = parser.parse_args()
    result = run(args.features, args.host, args.reference)
    with args.output.open("x") as f:
        json.dump(result, f, separators=(",", ":"))
        f.write("\n")
