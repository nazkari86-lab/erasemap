"""Count actual SQLite SELECT statements and compare the retrieved vectors with a full scan."""

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from erasemap.basket import init, load
from erasemap.catalog import quant, scores, top
from erasemap.target_store import TargetStore
from erasemap.transition import tables
from scripts.audit_bank77 import ROOT, require

OUT = ROOT / "benchmark/reads/sqlite.json"
QUERY = (208, 802, -1023, -1023, 1023, 379, 229, -1023)


def trial(owner, path):
    old, clean, _, _ = tables("click", owner)
    store = TargetStore.create(path, old, clean)
    changed = [r.index for r in store.manifest.changes]
    goal = scores(clean, QUERY)
    truth = [(-goal[j], j) for j in top(goal)]
    rows = []
    statements = []
    current = list(old)
    for n in range(0, len(changed) + 32, 32):
        count = min(n, len(changed))
        for j in changed[max(0, n - 32) : count]:
            current[j] = clean[j]
        statements.clear()
        with store.open_snapshot(current, trace=statements.append) as search:
            answer, indices = search(QUERY)
        sql = [s for s in statements if s.upper().startswith("SELECT")]
        require(
            sql == [f"SELECT coords FROM vectors WHERE id={i}" for i in indices], "Unexpected SQL"
        )
        require(answer == truth, "Incorrect final scores")
        rows.append(
            dict(
                written=count,
                pending=len(changed) - count,
                selects=len(sql),
                raw=top(scores(current, QUERY)),
                ids=indices,
            )
        )
    return dict(
        owner=owner,
        positions=len(old),
        target=top(goal),
        stages=rows,
        raw_errors=sum(s["raw"] != top(goal) for s in rows),
        pending=sum(s["pending"] for s in rows),
        selects=sum(s["selects"] for s in rows),
    )


def lookup(search, q, sql, truth):
    sql.clear()
    answer, ids = search(q)
    require(answer == truth, "Wrong top five, order or exact scores")
    require(sql == [f"SELECT coords FROM vectors WHERE id={j}" for j in ids], "SQL mismatch")
    return ids


def midpoint(source, owner, path):
    """Run identical held-out queries with and without a per-snapshot 16-row LRU."""
    old, clean, ids, model = tables(source, owner)
    store = TargetStore.create(path, old, clean)
    changed = [j for j in range(len(old)) if old[j] != clean[j]]
    half = len(changed) // 2
    current = list(old)
    for j in changed[:half]:
        current[j] = clean[j]
    pending = set(changed[half:])
    # One preload per snapshot, with enough memory for every remaining replacement.
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        preload = {
            j: tuple(
                json.loads(db.execute("SELECT coords FROM vectors WHERE id=?", (j,)).fetchone()[0])
            )
            for j in pending
        }
    require(all(preload.get(j, row) == clean[j] for j, row in enumerate(current)), "Preload")
    cold_sql, warm_sql = [], []
    raw = cold = warm = zero = 0
    with (
        store.open_snapshot(current, trace=cold_sql.append) as uncached,
        store.open_snapshot(current, cache_size=16, trace=warm_sql.append) as cached,
    ):
        for key in ids[32:]:
            q = quant(model.get(key, init(key)))
            goal = scores(clean, q)
            best = top(goal)
            truth = [(-goal[j], j) for j in best]
            raw += top(scores(current, q)) != best
            reads = lookup(uncached, q, cold_sql, truth)
            misses = lookup(cached, q, warm_sql, truth)
            require(set(misses) <= set(reads) <= pending, "Unexpected vector read")
            cold += len(reads)
            warm += len(misses)
            zero += not reads
    n = len(ids) - 32
    return n, raw, n * len(pending), cold, zero, warm, len(preload)


def check_catalogs(root):
    expected = {
        "click": (1664, 183, 103584, 2128, 677, 479, 996),
        "retail": (5384, 427, 84090, 2244, 4300, 395, 250),
    }
    print("source queries raw_errors pending selects no_selects cached_selects preload")
    for source, reference in expected.items():
        rows = [midpoint(source, i, root / f"{source}-{i}.db") for i in load(source).examples()]
        totals = tuple(map(sum, zip(*rows, strict=True)))
        print(source, *totals, flush=True)
        require(len(rows) == 16 and totals == reference, f"Changed results: {source}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--catalogs", action="store_true")
    opts = parser.parse_args()
    with TemporaryDirectory() as folder:
        if opts.catalogs:
            check_catalogs(Path(folder))
            raise SystemExit
        data = [trial(i, Path(folder) / f"{i}.db") for i in (161, 1)]
    if opts.write:
        with OUT.open("x") as f:
            json.dump(data, f, indent=2)
            f.write("\n")
    require(json.loads(OUT.read_bytes()) == data, "Trial changed")
    for row in data:
        print({k: v for k, v in row.items() if k != "stages"})
