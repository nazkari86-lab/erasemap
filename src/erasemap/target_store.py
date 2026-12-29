"""Build immutable clean generations in SQLite; query through a separate trusted manifest."""

import json
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from erasemap.bounded import Manifest
from erasemap.overlay import _rows


@dataclass(frozen=True, slots=True)
class TargetStore:
    path: Path
    manifest: Manifest

    @classmethod
    def create(cls, path, old, clean):
        """Create a new file only. Retain fingerprints and lengths, not the target vectors."""
        dest = Path(path).resolve()
        target = _rows(clean)
        manifest = Manifest.freeze(old, target)
        with dest.open("xb"):
            pass
        with closing(sqlite3.connect(dest)) as db, db:
            db.execute("CREATE TABLE vectors(id INTEGER PRIMARY KEY, coords TEXT NOT NULL)")
            db.executemany(
                "INSERT INTO vectors VALUES (?,?)",
                ((j, json.dumps(target[j], separators=(",", ":"))) for j in range(len(target))),
            )
        return cls(dest, manifest)

    @contextmanager
    def open_snapshot(self, current, *, cache_size=0, trace=None):
        """Return a search function yielding (ranking, IDs fetched from SQLite).

        cache_size limits the number of target rows reused within this transaction.
        Hits still undergo the same manifest checks. Set trace to observe SQLite statements.
        """
        if type(cache_size) is not int or cache_size < 0:
            raise ValueError("Expected a nonnegative integer cache size")
        state = self.manifest.bind(current)
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as db:
            if trace is not None:
                db.set_trace_callback(trace)
            db.execute("BEGIN")
            active = True
            misses = []

            @lru_cache(maxsize=cache_size)
            def fetch(j):
                item = db.execute("SELECT coords FROM vectors WHERE id=?", (j,)).fetchone()
                if item is None:
                    raise ValueError("Missing clean vector")
                misses.append(j)
                return json.loads(item[0])

            def search(q, k=5):
                if not active:
                    raise RuntimeError("Closed snapshot")
                misses.clear()
                answer, _ = state.query(q, fetch, k)
                return answer, misses.copy()

            try:
                yield search
            finally:
                active = False
                fetch.cache_clear()
