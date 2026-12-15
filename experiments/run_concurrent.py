"""Concurrent exact reads during in-place Clickstream updates on disposable Qdrant."""

import argparse
import json
import random
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
from heapq import nsmallest
from http.client import HTTPConnection
from pathlib import Path
from threading import Barrier, Event
from time import monotonic_ns
from urllib.parse import urlsplit

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from erasemap.basket import DATA, init
from erasemap.catalog import SIZE, K, Table, Vector, quant, scores
from erasemap.transition import tables
from scripts.qdrant_container import IMAGE, _docker, call, qdrant_container
from scripts.verify_catalog_qdrant import upsert, verify

RESULT = Path(__file__).resolve().parents[1] / "benchmark/results/concurrent.json"
PATH = "/collections/click_161"
OWNER, WITNESS = 161, 3712
BATCH, ROUNDS, READERS = 32, 16, 4
SIGNED = 32


def require(ok, message):
    if not ok:
        raise ValueError(message)


def connection(url):
    """Keep query sockets local to each reader and reuse them across requests."""
    address = urlsplit(url)
    require(address.hostname == "127.0.0.1" and address.port, "Expected isolated loopback port")
    return closing(HTTPConnection(address.hostname, address.port, timeout=35))


def query_points(conn, payload):
    conn.request(
        "POST",
        PATH + "/points/query",
        json.dumps(payload, allow_nan=False).encode(),
        {"Content-Type": "application/json"},
    )
    with conn.getresponse() as response:
        require(response.status == 200, f"Query returned HTTP {response.status}")
        return json.load(response)["result"]["points"]


def search(conn, query, size, k, excluded=(), spans=None):
    """Return (-score, ID) pairs. Qdrant can truncate ties in arbitrary order."""
    count = size - len(excluded)
    if count == 0:
        return []
    body = {"query": query, "params": {"exact": True}}
    if excluded:
        body["filter"] = {"must_not": [{"has_id": excluded}]}
    limit = min(k + 1, count)
    while True:
        body["limit"] = limit
        start = monotonic_ns()
        hits = query_points(conn, body)
        if spans is not None:
            spans.append((start, monotonic_ns()))
        ids = {p["id"] for p in hits}
        require(
            len(hits) == len(ids) == limit
            and all(type(i) is int and 0 <= i < size for i in ids)
            and ids.isdisjoint(excluded),
            "Incomplete or unfiltered base response",
        )
        ranked = sorted((-p["score"], p["id"]) for p in hits)
        if limit == count or ranked[k - 1][0] < ranked[-1][0]:
            return ranked[:k]
        limit = min(count, 2 * limit)


@dataclass(frozen=True)
class Delta:
    size: int
    ids: tuple[int, ...]
    vectors: Table

    @classmethod
    def freeze(cls, old, clean):
        ids = tuple(
            i for i, (a, b) in enumerate(zip(old, clean, strict=True)) if tuple(a) != tuple(b)
        )
        return cls(len(old), ids, tuple(tuple(clean[i]) for i in ids))

    def read(self, conn, query: Vector, k=K, spans=None):
        require(1 <= k <= self.size, "Invalid k")
        base = search(conn, query, self.size, k, self.ids, spans)
        candidates = [
            (-sum(a * b for a, b in zip(query, v, strict=True)), i)
            for i, v in zip(self.ids, self.vectors, strict=True)
        ]
        return nsmallest(k, base + candidates)


def oracle(clean, query, k=K):
    """Independent unrolled integer dot products and stable full sort in ID order."""
    values = scores(clean, query)
    order = sorted(range(len(clean)), key=values.__getitem__, reverse=True)
    return [(-values[i], i) for i in order[:k]]


def ids(ranking):
    return [i for _, i in ranking]


def barriers(url, conn, old, clean, delta, cases):
    """Stop after every acknowledged batch, including before the first write."""
    state = list(old)
    rows = []
    probe = cases[WITNESS][0]
    for start in range(0, len(delta.ids) + BATCH, BATCH):
        written = min(start, len(delta.ids))
        batch = delta.ids[max(0, start - BATCH) : written]
        if batch:
            upsert(url, PATH, clean, batch)
            for i in batch:
                state[i] = clean[i]
        inventory = verify(url, PATH, tuple(state), probe)
        ordered = membership = retries = 0
        for key, (query, truth) in cases.items():
            raw = search(conn, query, SIZE, K)
            spans = []
            served = delta.read(conn, query, spans=spans)
            require(served == truth, f"Barrier mismatch at {written}, query {key}")
            if written == len(delta.ids):
                require(raw == truth, f"Clean Qdrant mismatch, query {key}")
            ordered += ids(raw) != ids(truth)
            membership += set(ids(raw)) != set(ids(truth))
            retries += len(spans) - 1
            if key == WITNESS:
                require(ids(raw) == inventory["top"], "Raw witness disagrees with inventory")
                witness = {"raw": ids(raw), "served": ids(served), "clean": ids(truth)}
        rows.append(
            dict(
                written=written,
                catalogue_sha256=inventory["hash"],
                raw_ordered_id_errors=ordered,
                raw_membership_errors=membership,
                served_errors=0,
                extra_filtered_requests=retries,
                witness=witness,
            )
        )
    bad = [r["written"] for r in rows if r["witness"]["raw"] != r["witness"]["clean"]]
    require(bad == [32, 64, 96], "Lost the known mixed state")
    for row in rows:
        witness = row["witness"]
        if row["written"] in bad:
            require(
                set(witness["raw"]) - set(witness["clean"]) == {2375}
                and set(witness["clean"]) - set(witness["raw"]) == {446},
                "Wrong mixed-state membership",
            )
    require(state == list(clean) and not rows[-1]["raw_ordered_id_errors"], "Final drift")
    return rows


def signed_query(rng):
    return tuple(rng.randint(-1023, 1023) for _ in range(8))


def reader(url, delta, queries, offset, ready, stop):
    observations = []
    rng = random.Random(1000 + offset)
    with connection(url) as conn:
        ready.wait(timeout=30)
        while not stop.is_set():
            index = len(observations)
            # Generate a new vector on the reader thread, after the start gate.
            query = (
                signed_query(rng) if index % 4 == 0 else queries[(offset + index) % len(queries)]
            )
            spans = []
            if delta is None:
                answer = search(conn, query, SIZE, K, spans=spans)
            else:
                answer = delta.read(conn, query, spans=spans)
            observations.append((spans, query, answer))
    return observations


def stress(url, old, clean, delta, cases):
    # Readers see neither the reference rankings nor the full clean table.
    references = {q: truth for q, truth in cases.values()}
    queries = tuple(references)
    metrics = {
        name: dict(
            reads=0,
            overlapping_reads=0,
            fresh_overlaps=0,
            overlapping_rounds=0,
            ordered_id_errors=0,
        )
        for name in ("raw", "served")
    }
    with ThreadPoolExecutor(max_workers=READERS) as pool:
        for turn in range(ROUNDS):
            upsert(url, PATH, old, delta.ids)
            ready, stop = Barrier(READERS + 1), Event()
            jobs = []
            for i in range(READERS):
                overlay = delta if i % 2 else None
                offset = ((turn * READERS + i) // 2) * 5
                jobs.append(pool.submit(reader, url, overlay, queries, offset, ready, stop))
            writes = []
            try:
                ready.wait(timeout=30)
                for j in range(0, len(delta.ids), BATCH):
                    start = monotonic_ns()
                    upsert(url, PATH, clean, delta.ids[j : j + BATCH])
                    writes.append((start, monotonic_ns()))
            finally:
                stop.set()
            active = set()
            for i, job in enumerate(jobs):
                method = "served" if i % 2 else "raw"
                row = metrics[method]
                for spans, query, answer in job.result():
                    fresh = query not in references
                    truth = oracle(clean, query) if fresh else references[query]
                    if method == "served":
                        require(answer == truth, "Concurrent served score or ID mismatch")
                    overlap = any(a < d and c < b for a, b in spans for c, d in writes)
                    row["reads"] += 1
                    row["ordered_id_errors"] += ids(answer) != ids(truth)
                    row["overlapping_reads"] += overlap
                    row["fresh_overlaps"] += fresh and overlap
                    if overlap:
                        active.add(method)
            for method in active:
                metrics[method]["overlapping_rounds"] += 1
            # Check before the next reset can hide a bad write.
            final = verify(url, PATH, clean, cases[WITNESS][0])
    return metrics, final


def check_dynamic(metrics):
    for name in ("raw", "served"):
        row = metrics[name]
        require(
            all(type(x) is int for x in row.values())
            and 0 < row["fresh_overlaps"] <= row["overlapping_reads"] <= row["reads"]
            and 2 <= row["overlapping_rounds"] <= min(ROUNDS, row["overlapping_reads"])
            and 0 <= row["ordered_id_errors"] <= row["reads"],
            f"Invalid {name} concurrency measurements",
        )
    require(not metrics["served"]["ordered_id_errors"], "Concurrent served errors")


def check(fresh, saved):
    require(fresh["deterministic"] == saved["deterministic"], "Benchmark changed")
    check_dynamic(saved["parallel"])
    check_dynamic(fresh["parallel"])


def run():
    old, clean, keys, model = tables("click", OWNER)
    delta = Delta.freeze(old, clean)
    # The harness alone holds the full clean oracle. No queries enter the frozen delta.
    queries = {key: quant(model.get(key, init(key))) for key in keys}
    rng = random.Random(41)
    for i in range(SIGNED):
        queries[f"signed-{i}"] = signed_query(rng)
    queries["tie"] = (0,) * 8
    cases = {key: (q, oracle(clean, q)) for key, q in queries.items()}
    names = []
    with qdrant_container(identity=names) as url:
        call(url, PATH, method="PUT", payload={"vectors": {"size": 8, "distance": "Dot"}})
        upsert(url, PATH, old, list(range(SIZE)))
        with connection(url) as conn:
            rows = barriers(url, conn, old, clean, delta, cases)
        parallel, final = stress(url, old, clean, delta, cases)
        require(final["hash"] == rows[-1]["catalogue_sha256"], "Final inventory mismatch")
    require(
        len(names) == 1 and not _docker("ps", "-aq", "--filter", f"name=^/{names[0]}$"),
        "Disposable container not removed",
    )
    check_dynamic(parallel)
    fixed = dict(
        image=IMAGE,
        source="UCI Clickstream",
        data_sha256=DATA["click"],
        owner=OWNER,
        size=SIZE,
        changed=len(delta.ids),
        retained_unchanged=SIZE - len(delta.ids),
        k=K,
        batch=BATCH,
        rounds=ROUNDS,
        clean_inventories_after_rounds=ROUNDS,
        readers=READERS,
        contexts=len(keys),
        signed_queries=SIGNED,
        zero_query=True,
        witness_context=WITNESS,
        queries_sha256=sha256(json.dumps(queries).encode()).hexdigest(),
        barrier_reads_per_method=len(cases) * len(rows),
        barriers=rows,
        final_catalogue_sha256=final["hash"],
        container_removed=True,
    )
    return dict(deterministic=fixed, parallel=parallel)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    report = run()
    if args.check:
        check(report, json.loads(RESULT.read_bytes()))
    else:
        with RESULT.open("x", encoding="utf-8") as out:
            json.dump(report, out, indent=2, allow_nan=False)
            out.write("\n")
    print(json.dumps(report["parallel"]))


if __name__ == "__main__":
    main()
