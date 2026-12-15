"""Adapted TOFU split, real Qdrant and a fixed question-to-answer ridge projection."""

import argparse
import hashlib
import io
import json
from pathlib import Path
from urllib.request import urlopen

import numpy as np

from erasemap.live_audit_panel import AuditPanel
from experiments.large_features import pairs
from experiments.run_connected import require
from experiments.run_large_ridge import digest, solve, stats, update
from scripts.qdrant_container import IMAGE, call, qdrant_container

ROOT = Path(__file__).resolve().parents[1] / "benchmark/results"


def inventory(url, name, items):
    expected = {i: (o, np.asarray(vec[1:], dtype=np.float32)) for i, o, vec in items}
    page = dict(limit=128, with_payload=True, with_vector=True)
    hits = 0
    while True:
        out = call(url, f"/collections/{name}/points/scroll", method="POST", payload=page)["result"]
        for point in out["points"]:
            owner, v = expected.pop(point["id"])
            require(point["payload"] == {"owner": owner}, "Unexpected metadata")
            # The wire representation is the shortest decimal for the stored float32.
            require(
                np.array_equal(v, np.asarray(point["vector"], dtype=np.float32)), "Vector mismatch"
            )
            hits += int(owner == "1")
        if out["next_page_offset"] is None:
            break
        page["offset"] = out["next_page_offset"]
    require(not expected, "Missing points")
    return hits


def ranked_hits(url, name, queries, ids):
    totals = 0
    for start in range(0, len(ids), 16):
        block = queries[start : start + 16]
        req = [
            dict(
                query=q.tolist(),
                params=dict(exact=True),
                limit=1,
                with_payload=False,
                with_vector=False,
            )
            for q in block
        ]
        rows = call(
            url, f"/collections/{name}/points/query/batch", method="POST", payload={"searches": req}
        )["result"]
        for item, target in zip(rows, ids[start : start + 16], strict=True):
            require(len(item["points"]) == 1, "Incomplete query")
            totals += int(item["points"][0]["id"] == target)
    return totals


def one(url, split, x, y, state, expected):
    full = pairs("full")
    mapping = {r: i for i, r in enumerate(full)}
    ids = [mapping[r] for r in pairs("forget" + split)]
    gone = set(ids)
    retained = [i for i in range(len(full)) if i not in gone]
    clean = update(state, x[ids], y[ids], -1)
    fit = solve(clean)
    require(digest(fit) == expected["solution"], "Ridge result differs")
    points = (y / np.linalg.norm(y, axis=1, keepdims=True)).astype(np.float32)
    before = (x[ids] @ solve(state)).astype(np.float32)
    corrected = (x[ids] @ fit).astype(np.float32)
    name = "synthetic_" + split
    path = "/collections/" + name
    call(url, path, method="PUT", payload={"vectors": {"size": 768, "distance": "Dot"}})
    call(
        url,
        path + "/index?wait=true",
        method="PUT",
        payload={"field_name": "owner", "field_schema": "keyword"},
    )
    items = [(i, "1" if i in gone else "0", [0, *v.tolist()]) for i, v in enumerate(points)]
    remaining = [items[i] for i in retained]
    for start in range(0, len(items), 128):
        rows = [
            dict(id=i, vector=q[1:], payload=dict(owner=owner))
            for i, owner, q in items[start : start + 128]
        ]
        call(url, path + "/points?wait=true", method="PUT", payload=dict(points=rows))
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
    snapshot = call(url, path + "/snapshots?wait=true", method="POST")["result"]["name"]
    # The generic helper caps JSON at 4 MiB. Binary snapshot contains 4000 x 768 floats.
    with urlopen(url + path + "/snapshots/" + snapshot, timeout=45) as response:
        blob = response.read(64 * 1024**2 + 1)
    require(0 < len(blob) <= 64 * 1024**2, "Snapshot out of bounds")
    counts = [inventory(url, name, items)]
    hits = [ranked_hits(url, name, before, ids), ranked_hits(url, name, corrected, ids)]

    def clear(collection):
        call(
            url,
            f"/collections/{collection}/points/delete?wait=true",
            method="POST",
            payload={"points": ids},
        )
        counts.append(inventory(url, collection, remaining))
        hits.append(ranked_hits(url, collection, corrected, ids))

    clear(name)
    restored = panel.restore_qdrant("1", io.BytesIO(blob), len(blob))
    require(
        restored["live_stable"] and restored["returned_count"] == len(ids),
        "Unreadable restored IDs",
    )
    copy = restored["recovery"]["collection"]
    counts.append(inventory(url, copy, items))
    hits.append(ranked_hits(url, copy, corrected, ids))
    clear(copy)
    require(
        inventory(url, name, remaining) == 0 and counts == [len(ids), 0, len(ids), 0],
        "Unstable primary",
    )
    require(hits[2] == hits[4] == 0 and hits[1] == hits[3], "Snapshot replay mismatch")
    return dict(
        split=split,
        remaining=len(remaining),
        inventory=counts,
        top1_exact_id=hits,
        target_ids=len(ids),
        clean_weights=digest(fit),
    )


def run(feature_file, reference_path):
    reference = json.loads(reference_path.read_text())
    rows = reference["tofu"]["trials"]
    require([r["split"] for r in rows] == ["01", "05", "10"], "Missing TOFU split")
    with np.load(feature_file, allow_pickle=False) as data:
        for k in ("question", "answer"):
            require(digest(data[k]) == reference["info"][k]["sha256"], "Unknown cached vectors")
        x, y = (data[k][:4000].astype(np.float64) for k in ("question", "answer"))
    state = stats(x, y)
    trials = []
    with qdrant_container() as url:
        for row in reference["tofu"]["trials"]:
            report = one(url, row["split"], x, y, state, row)
            print(report, flush=True)
            trials.append(report)
    return dict(
        image=IMAGE,
        code=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        hit_order=["original", "model_only", "both", "old_index", "recleaned"],
        trials=trials,
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("features", type=Path)
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--reference", type=Path, default=ROOT / "large-ridge.json")
    args = cli.parse_args()
    result = run(args.features, args.reference)
    with args.output.open("x") as file:
        json.dump(result, file, indent=2, allow_nan=False)
        file.write("\n")
