"""Read-only reconciliation of SQLite files and tables in a declared directory."""

import os
import sqlite3
import stat
from contextlib import closing
from pathlib import Path
from time import monotonic

from erasemap.live_stores import load_stores

LIMIT = 10000
HEADER = b"SQLite format 3\x00"


def check(root: Path, config: Path):
    if root.is_symlink() or not root.is_dir():
        raise ValueError("Expected a directory, not a link")
    root = root.resolve(strict=True)
    expected = {}
    for s in load_stores(config):
        if s.kind == "sqlite":
            file = Path(s.location)
            if not file.is_relative_to(root):
                raise ValueError("All configured SQLite files must be inside the selected folder")
            expected.setdefault(file, {}).setdefault(s.table, set()).update(
                (s.column, *s.preview_columns)
            )
    if not expected:
        raise ValueError("Configure at least one SQLite table")
    issues = []
    pending = [root]
    found = set()
    total = checked = 0

    def flag(path, reason, table=None):
        issues.append(dict(file=path.relative_to(root).as_posix(), reason=reason, table=table))

    while pending:
        directory = pending.pop()
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    total += 1
                    if total > LIMIT:
                        raise ValueError("Inventory limit exceeded. Select a smaller folder.")
                    path = Path(entry.path)
                    try:
                        mode = entry.stat(follow_symlinks=False).st_mode
                        if stat.S_ISDIR(mode):
                            pending.append(path)
                            continue
                        if not stat.S_ISREG(mode):
                            flag(path, "SKIPPED_LINK_OR_SPECIAL")
                            continue
                        if path.name.endswith(("-wal", "-shm", "-journal")):
                            flag(path, "SIDECAR")
                            continue
                        with path.open("rb") as f:
                            header = f.read(16)
                        if header != HEADER:
                            if path in expected or path.suffix.lower() in {
                                ".db",
                                ".sqlite",
                                ".sqlite3",
                                ".db3",
                                ".bak",
                                ".backup",
                                ".dump",
                                ".snapshot",
                                ".zip",
                                ".tar",
                                ".gz",
                                ".xz",
                                ".7z",
                                ".bz2",
                                ".zst",
                            }:
                                flag(path, "UNKNOWN_FORMAT")
                            continue
                        found.add(path)
                        if path not in expected:
                            flag(path, "UNREGISTERED_FILE")
                            continue
                        # Only inspect a quiescent, self-contained database. Never create WAL files.
                        if any(
                            Path(str(path) + suffix).exists()
                            for suffix in ("-wal", "-shm", "-journal")
                        ):
                            flag(path, "NOT_STANDALONE")
                            continue
                        with closing(
                            sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)
                        ) as db:
                            db.execute("PRAGMA trusted_schema=OFF")
                            db.execute("PRAGMA query_only=ON")
                            deadline = monotonic() + 3
                            db.set_progress_handler(
                                lambda deadline=deadline: int(monotonic() > deadline), 500
                            )
                            rows = db.execute(
                                "SELECT name,type FROM pragma_table_list WHERE schema='main' "
                                "AND substr(name,1,7)!='sqlite_'"
                            ).fetchall()
                            seen = set()
                            for table, kind in rows:
                                if kind != "table" or table not in expected[path]:
                                    flag(path, "UNREGISTERED_OBJECT", table)
                                    continue
                                seen.add(table)
                                fields = {
                                    t[0]
                                    for t in db.execute(
                                        "SELECT name FROM pragma_table_xinfo(?)", (table,)
                                    )
                                }
                                if not expected[path][table] <= fields:
                                    flag(path, "MISSING_COLUMN", table)
                                else:
                                    checked += 1
                            for table in set(expected[path]) - seen:
                                flag(path, "MISSING_TABLE", table)
                    except (OSError, sqlite3.Error, UnicodeError):
                        flag(path, "UNREADABLE")
        except OSError:
            flag(directory, "UNREADABLE_DIRECTORY")
    for missing in set(expected) - found:
        flag(missing, "NOT_VERIFIED")
    return dict(
        scope="standalone_sqlite_schema_only",
        status="REVIEW_REQUIRED" if issues else "INVENTORY_MATCH",
        sqlite_files=len(found),
        tables_checked=checked,
        issues=sorted(issues, key=lambda x: (x["file"], x["reason"], x["table"] or "")),
    )


def command(args):
    import json

    result = check(args.folder, args.config)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 3 if result["issues"] else 0
