import json
import sqlite3
from contextlib import closing

import pytest

from scripts.pilot import run


def test_pilot_preserves_both_inputs(tmp_path):
    config = tmp_path / "stores.json"
    live = tmp_path / "live.db"
    old = tmp_path / "old.db"
    config.write_text(
        json.dumps(
            {
                "stores": [
                    dict(
                        name="source",
                        kind="sqlite",
                        path=live.name,
                        table="data",
                        subject_column="owner",
                    )
                ]
            }
        )
    )
    for p in [live, old]:
        with closing(sqlite3.connect(p)) as db, db:
            db.executescript("create table data(owner text);insert into data values ('b'),(null);")
            if p == old:
                db.execute("insert into data values ('a')")
    originals = live.read_bytes(), old.read_bytes()
    result = run(config, old, "a")
    assert result["result"] == "ARCHIVE_HAS_ROWS"
    assert result["working"]["before"] == 0
    assert result["archive"] == dict(before=1, after=0, others_unchanged=True, other_rows=2)
    assert originals == (live.read_bytes(), old.read_bytes())
    with pytest.raises(ValueError):
        run(config, live, "a")
