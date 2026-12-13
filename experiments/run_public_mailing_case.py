"""Replay the published 1997 Irish mailing-list case using fictional subscriptions."""

import json
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from erasemap.workspace import LocalErasureWorkspace

SOURCE = "https://www.dataprotection.ie/sites/default/files/uploads/2018-12/annual_report_1997.pdf"
STORES = ("records", "projection", "managed_snapshot")
OLD = ("former-member", "postal-list", "fictional-address-A")
ACTIVE = {
    ("active-member-B", "postal-list", "fictional-address-B"),
    ("active-member-C", "postal-list", "fictional-address-C"),
}


def check(path, expected):
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as db:
        result = {}
        for store in STORES:
            rows = set(db.execute(f"SELECT subject_id, record_id, payload FROM {store}"))
            if rows != expected:
                raise ValueError(f"Unexpected mailing list in {store}")
            result[store] = {
                "outdated_address_present": OLD in rows,
                "other_subscriptions_exact": len(rows & ACTIVE),
            }
        return result


def run(directory):
    live_path = directory / "mailing.sqlite"
    backup = directory / "old-list.sqlite"
    ordinary = directory / "ordinary.sqlite"
    guarded = directory / "guarded.sqlite"
    live = LocalErasureWorkspace.initialize(live_path)
    for row in sorted(ACTIVE | {OLD}):
        live.put(*row)
    live.snapshot()
    live.backup(backup)
    plan = live.prepare(OLD[0])
    live.approve(plan["plan_id"], plan["plan_digest"])
    live.execute(plan["plan_id"])
    before_restore = check(live_path, ACTIVE)
    with closing(sqlite3.connect(f"{backup.as_uri()}?mode=ro", uri=True)) as before:
        with closing(sqlite3.connect(ordinary)) as out:
            before.backup(out)
    ordinary_result = check(ordinary, ACTIVE | {OLD})
    live.restore(backup, guarded)
    journal_result = check(guarded, ACTIVE)
    LocalErasureWorkspace(guarded).replay()
    return {
        "case_source": SOURCE, "case_reference": "Case study 11, page 30",
        "historical_event": (
            "An education provider restored an outdated postal mailing list during maintenance."
        ),
        "study_scope": (
            "Local reconstruction with 3 fictional list entries, one excluded address and one "
            "managed replay. No access to the institution, personal data, or delivery system."
        ),
        "before_restore": before_restore,
        "ordinary_restore": ordinary_result,
        "guarded_restore": journal_result,
        "after_replay": check(guarded, ACTIVE),
    }


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="erasemap-mailing-case-") as tmp:
        print(json.dumps(run(Path(tmp)), indent=2, sort_keys=True))
