"""Count actual SQLite SELECT statements and compare the retrieved vectors with a full scan."""

import argparse
import json
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from erasemap.catalog import scores, top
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
    connect = sqlite3.connect

    def trace(*args, **kwargs):
        connection = connect(*args, **kwargs)
        connection.set_trace_callback(statements.append)
        return connection

    current = list(old)
    for n in range(0, len(changed) + 32, 32):
        count = min(n, len(changed))
        for j in changed[max(0, n - 32) : count]:
            current[j] = clean[j]
        statements.clear()
        with patch.object(sqlite3, "connect", trace), store.open_snapshot(current) as search:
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


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    opts = parser.parse_args()
    with TemporaryDirectory() as folder:
        data = [trial(i, Path(folder) / f"{i}.db") for i in (161, 1)]
    if opts.write:
        with OUT.open("x") as f:
            json.dump(data, f, indent=2)
            f.write("\n")
    require(json.loads(OUT.read_bytes()) == data, "Trial changed")
    for row in data:
        print({k: v for k, v in row.items() if k != "stages"})
