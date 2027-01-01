"""Rehearse an erasure on two disposable SQLite copies. Never modify the sources."""

import argparse
import json
from pathlib import Path

from erasemap.live_stores import load_stores, valid_subject
from erasemap.sqlite_rehearsal import rehearse_paths


def run(config: Path, archive: Path, subject: str):
    valid_subject(subject)
    stores = load_stores(config)
    if len(stores) != 1 or stores[0].kind != "sqlite":
        raise ValueError("Configure one SQLite table")
    store = stores[0]
    src = Path(store.location)
    if src.samefile(archive):
        raise ValueError("Provide two distinct databases")
    return rehearse_paths(store, archive, subject)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("config", type=Path)
    p.add_argument("archive", type=Path)
    p.add_argument("subject")
    a = p.parse_args()
    print(json.dumps(run(a.config, a.archive, a.subject), indent=2))
