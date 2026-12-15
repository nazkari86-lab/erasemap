"""Replay real Qdrant snapshots in a disposable container with no user data."""

import argparse
import json
import re
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from erasemap.catalog import SIZE, fingerprint, mix, scores, top, trial
from scripts.verify_qdrant_recovery import call, qdrant_container
from scripts.verify_recovery_offline import docker_architecture, load_local_images


def upsert(url, path, table, ids):
    for j in range(0, len(ids), 512):
        points = [dict(id=i, vector=table[i], payload={"item": i}) for i in ids[j : j + 512]]
        r = call(url, path + "/points?wait=true", method="PUT", payload={"points": points})
        if r["result"]["status"] != "completed":
            raise ValueError("Incomplete update")


def verify(url, path, table, query):
    result = call(
        url,
        path + "/points/scroll",
        method="POST",
        payload=dict(with_vector=True, with_payload=True, limit=SIZE + 1),
    )["result"]
    points = result["points"]
    if result["next_page_offset"] is not None or len(points) != SIZE:
        raise ValueError("Unexpected cardinality")
    for i, p in enumerate(points):
        if (
            type(p["id"]) is not int
            or p["id"] != i
            or p["payload"] != {"item": i}
            or tuple(p["vector"]) != table[i]
        ):
            raise ValueError("Catalogue drift")
    hits = call(
        url,
        path + "/points/query",
        method="POST",
        payload={"query": query, "limit": SIZE, "params": {"exact": True}},
    )["result"]["points"]
    expected = scores(table, query)
    actual = tuple(p["score"] for p in sorted(hits, key=lambda p: p["id"]))
    if sorted(p["id"] for p in hits) != list(range(SIZE)) or expected != actual:
        raise ValueError("Score drift")
    return {"top": top(actual), "hash": fingerprint(table)}


def restore(url, path, blob):
    boundary = uuid4().hex
    prefix = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="snapshot"; '
        'filename="old.snapshot"\r\nContent-Type: application/octet-stream\r\n\r\n'
    ).encode()
    r = call(
        url,
        path + "/snapshots/upload?wait=true&priority=snapshot&checksum=" + sha256(blob).hexdigest(),
        method="POST",
        headers={"Content-Type": "multipart/form-data; boundary=" + boundary},
        payload=prefix + blob + f"\r\n--{boundary}--\r\n".encode(),
    )
    if r["result"] is not True:
        raise ValueError("Snapshot restore failed")


def challenge(url, record):
    source, owner = record["source"], record["owner"]
    sample = trial(source, owner)
    if sample.report != record:
        raise ValueError("Study changed")
    old, clean, q = sample.old, sample.clean, sample.query
    case = record["case"]
    live = f"/collections/{source}_{owner}"
    isolated = live + "_copy"
    call(url, live, method="PUT", payload={"vectors": {"size": 8, "distance": "Dot"}})
    upsert(url, live, old, list(range(SIZE)))
    before = verify(url, live, old, q)
    name = call(url, live + "/snapshots?wait=true", method="POST")["result"]["name"]
    if not re.fullmatch(r"[a-zA-Z0-9_.-]+\.snapshot", name):
        raise ValueError("Unexpected filename")
    blob = call(url, live + "/snapshots/" + name)
    changed = [i for i in range(SIZE) if old[i] != clean[i]]
    upsert(url, live, clean, changed)
    after = verify(url, live, clean, q)
    restore(url, isolated, blob)
    returned = verify(url, isolated, old, q)
    stale = case["stale"]
    upsert(url, isolated, clean, [i for i in changed if i not in stale])
    partial = verify(url, isolated, mix(clean, old, stale), q)
    upsert(url, isolated, clean, stale)
    repaired = verify(url, isolated, clean, q)
    if (
        before != returned
        or after != repaired
        or verify(url, live, clean, q) != after
        or partial["top"] != case["mixed"]
        or partial["hash"] != record["mixed_hash"]
    ):
        raise ValueError("State mismatch")
    print(source, owner, case["context"], stale, partial["top"], flush=True)
    return dict(
        source=source,
        owner=owner,
        context=case["context"],
        stale=stale,
        changed=len(changed),
        before=before,
        after=after,
        returned=returned,
        partial=partial,
        repaired=repaired,
        live_unchanged=True,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--images", type=Path)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--output", type=Path)
    group.add_argument("--check", type=Path)
    args = parser.parse_args()
    rows = json.loads(Path("benchmark/results/catalog-v1.json").read_bytes())["results"]
    opts = {}
    if args.images:
        arch = docker_architecture()
        image, _ = load_local_images(args.images, arch)
        opts = {"image": image, "platform": "linux/" + arch}
    with qdrant_container(**opts) as url:
        results = []
        for source in ("retail", "click"):
            examples = rows[source]["rows"]
            best = min(examples, key=lambda r: (not r["case"]["extra"], not r["changed"]))
            results.append(challenge(url, best))
            if source == "retail" and best["owner"] != 317:
                results.append(challenge(url, next(r for r in examples if r["owner"] == 317)))
    data = json.dumps(results, sort_keys=True, indent=2) + "\n"
    if args.check:
        if data != args.check.read_text():
            raise ValueError("Qdrant evidence differs")
    else:
        args.output.write_text(data)


if __name__ == "__main__":
    main()
