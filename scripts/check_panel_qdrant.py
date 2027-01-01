"""Exercise the panel's comparison on two isolated, paginated Qdrant collections."""

import json

from erasemap.live_audit_panel import AuditPanel
from erasemap.overview import overview
from scripts.qdrant_container import call, qdrant_container


def check(address):
    for name in ("working", "archive"):
        root = "/collections/" + name
        call(address, root, method="PUT", payload={"vectors": {"size": 2, "distance": "Dot"}})
        call(
            address,
            root + "/index?wait=true",
            method="PUT",
            payload={"field_name": "owner", "field_schema": "keyword"},
        )
        # Interleave other owners and place both differences beyond the first page.
        points = []
        for n in range(40):
            old = name == "archive"
            if not old and n == 38:
                continue
            points.append(
                dict(
                    id=n,
                    payload={"owner": "target" if n % 2 == 0 else "control"},
                    vector=[1.0, float(old and n == 34)],
                )
            )
        call(address, root + "/points?wait=true", method="PUT", payload={"points": points})

    panel = AuditPanel(None)
    panel.connect_qdrant(
        dict(
            url=address,
            key="",
            collection="working",
            restored="archive",
            field="owner",
            subject_type="keyword",
            vectors="yes",
            fields="",
        )
    )
    report = overview((), panel, "target", panel.revision)
    row = report["observations"][0]
    counts = tuple(row.get(k) for k in ("live", "copy", "returned", "changed"))
    if (
        not row["complete"]
        or counts != (19, 20, 1, 1)
        or report["issues"] != ["LIVE_SIGNAL", "COPY_SIGNAL", "CHANGED"]
    ):
        raise ValueError(report)
    control = overview((), panel, "control", panel.revision)
    if control["issues"] != ["LIVE_SIGNAL"] or not control["observations"][0]["complete"]:
        raise ValueError(control)
    empty = overview((), panel, "missing", panel.revision)
    if empty["status"] != "NO_SIGNAL_IN_SCOPE":
        raise ValueError(empty)
    return dict(live=counts[0], copy=counts[1], returned=counts[2], changed=counts[3])


if __name__ == "__main__":
    with qdrant_container() as address:
        print(json.dumps(check(address)))
