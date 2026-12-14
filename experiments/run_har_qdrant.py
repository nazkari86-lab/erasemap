"""Isolated cross-store study. Only the disposable loopback container receives writes."""

from __future__ import annotations

import argparse
import json
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from typing import Any

from erasemap import __version__
from erasemap.continuation import FEATURES, Study, differences, summarize
from erasemap.live_audit_panel import AuditPanel
from erasemap.ridge_state import Row
from erasemap.training_audit import run_neural
from scripts.verify_qdrant_recovery import call, qdrant_container
from scripts.verify_recovery_offline import docker_architecture, load_local_images
from scripts.verify_recovery_receipt import kit_manifest

LIVE = "erasemap_har"
ROOT = Path(__file__).resolve().parents[1]
Records = dict[int, tuple[int, Row]]


def read_points(address: str, name: str) -> Records:
    result: Records = {}
    offset = None
    for _ in range(40):
        payload: dict[str, Any] = {"limit": 256, "with_payload": True, "with_vector": True}
        if offset is not None:
            payload["offset"] = offset
        page = call(address, f"/collections/{name}/points/scroll", method="POST", payload=payload)[
            "result"
        ]
        for p in page["points"]:
            key = p["id"]
            vector = p["vector"]
            fields = p["payload"]
            if (
                type(key) is not int
                or key in result
                or len(vector) != FEATURES
                or type(fields["owner"]) is not int
                or type(fields["activity"]) is not int
                or any(type(v) not in (int, float) or int(v) != v for v in vector)
            ):
                raise ValueError("Invalid point")
            result[key] = (fields["owner"], (fields["activity"], *map(int, vector)))
        offset = page["next_page_offset"]
        if offset is None:
            return result
    raise ValueError("Incomplete Qdrant scan")


def check(
    address: str,
    start: int,
    length: int,
    seed: int | None = None,
    budget: int = 8,
    damage: bool = False,
) -> dict[str, Any]:
    study = Study()
    case = study.run(start, length)
    owners = case["deleted"]
    source: Records = dict(
        enumerate(((person, row) for person, rows in study.data.people.items() for row in rows), 1)
    )
    retained = {k: v for k, v in source.items() if v[0] not in owners}
    points = [
        {"id": i, "payload": {"owner": owner, "activity": row[0]}, "vector": row[1:]}
        for i, (owner, row) in source.items()
    ]
    path = "/collections/" + LIVE
    call(address, path, method="PUT", payload={"vectors": {"size": FEATURES, "distance": "Euclid"}})
    call(
        address,
        path + "/index?wait=true",
        method="PUT",
        payload={"field_name": "owner", "field_schema": "integer"},
    )
    for i in range(0, len(points), 256):
        call(
            address,
            path + "/points?wait=true",
            method="PUT",
            payload={"points": points[i : i + 256]},
        )
    if read_points(address, LIVE) != source:
        raise ValueError("Initial vector mismatch")
    filename = call(address, path + "/snapshots?wait=true", method="POST")["result"]["name"]
    if "/" in filename or not filename.endswith(".snapshot"):
        raise ValueError("Unexpected snapshot name")
    snapshot = call(address, path + "/snapshots/" + filename)
    if not isinstance(snapshot, bytes) or not snapshot:
        raise ValueError("Missing snapshot")

    def delete(collection: str) -> Records:
        call(
            address,
            f"/collections/{collection}/points/delete?wait=true",
            method="POST",
            payload={"filter": {"must": [{"key": "owner", "match": {"any": owners}}]}},
        )
        after = read_points(address, collection)
        if after != retained:
            raise ValueError("Unexpected records after Qdrant deletion")
        return after

    live = delete(LIVE)
    panel = AuditPanel(None)
    panel.connect_qdrant(
        dict(
            url=address, key="", collection=LIVE, field="owner", subject_type="integer", restored=""
        )
    )
    # The dashboard restores once into a unique collection. Scan every owner afterwards.
    audit: dict[str, Any] = panel.restore_qdrant(str(start), BytesIO(snapshot), len(snapshot))
    name = audit["recovery"]["collection"]
    if (
        not name.startswith("erasemap_restore_")
        or not audit["returned"]
        or audit["recovery"]["snapshot_sha256"] != sha256(snapshot).hexdigest()
    ):
        raise ValueError("Unconfirmed snapshot")
    restored = read_points(address, name)
    if restored != source:
        raise ValueError("Unexpected restored content")
    protected = delete(name)
    if read_points(address, LIVE) != live:
        raise ValueError("Live collection changed")
    observations = {}
    for key, records, reference in (
        ("live", live, "subtraction"),
        ("restored", restored, "old"),
        ("protected", protected, "replay"),
    ):
        recovered = summarize(row for _, row in records.values())
        next_state = recovered.combine(study.update)
        expected = case["comparisons"][reference]
        clean = summarize(row for _, row in retained.values())
        delta = differences(
            study.labels(next_state.fit()), study.labels(clean.combine(study.update).fit())
        )
        if (
            recovered.digest != expected["state_digest"]
            or next_state.digest != expected["next_digest"]
            or delta != expected["next_changed_labels"]
        ):
            raise ValueError("Qdrant continuation differs from SQLite")
        observations[key] = {
            "rows": len(records),
            "target": sum(owner in owners for owner, _ in records.values()),
            "state": recovered.digest,
            "continued": next_state.digest,
            "different_answers": delta,
        }
    case["vector_replay"] = {
        "snapshot_sha256": sha256(snapshot).hexdigest(),
        "checked_points": len(source),
        "observations": observations,
    }
    if seed is not None:
        case["neural"] = run_neural(
            study, case, [protected[k] for k in sorted(protected)], seed, budget, damage
        )
        case["schema"] = "erasemap.joint.v1"
    return case


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, choices=[17, 41, 83])
    parser.add_argument("--budget", type=int, choices=range(17), default=8)
    parser.add_argument("--damage", action="store_true")
    parser.add_argument("--start", type=int, default=1)
    parser.add_argument("--length", type=int, default=1)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    manifest = kit_manifest(ROOT)
    if manifest["version"] != __version__ or args.output.exists():
        raise ValueError("Check installation and output path")
    arch = docker_architecture()
    image, _ = load_local_images(ROOT / "images", arch)
    with qdrant_container(image, platform=f"linux/{arch}") as address:
        result = check(address, args.start, args.length, args.seed, args.budget, args.damage)
    if kit_manifest(ROOT) != manifest:
        raise ValueError("Installation changed during replay")
    result["vector_replay"].update(commit=manifest["commit"], platform=f"linux/{arch}", image=image)
    with args.output.open("x", encoding="utf-8") as f:
        json.dump(result, f, allow_nan=False, indent=2)
    print("Qdrant and SQLite checks matched", result["subject"], flush=True)


if __name__ == "__main__":
    main()
