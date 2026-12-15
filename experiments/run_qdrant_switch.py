"""Measured local writes and reads. No user collections or remote credentials."""

import argparse
import json
import statistics
import time
from pathlib import Path
from uuid import uuid4

from erasemap.catalog import quant, scores, top
from erasemap.publication import recommend, schedule
from erasemap.transition import tables
from scripts.qdrant_container import IMAGE, call, qdrant_container
from scripts.verify_catalog_qdrant import upsert, verify


def test_case(url, method, old, clean, q, sample=None):
    start = time.perf_counter
    prefix = "study_" + uuid4().hex
    alias = prefix + "_read"

    def make(name):
        path = "/collections/" + name
        call(url, path, method="PUT", payload={"vectors": {"size": 8, "distance": "Dot"}})
        return path

    def point(name, replace=False):
        ops = [{"delete_alias": {"alias_name": alias}}] if replace else []
        ops.append({"create_alias": {"collection_name": name, "alias_name": alias}})
        call(url, "/collections/aliases", method="POST", payload={"actions": ops})

    path = make(prefix)
    all_items = list(range(len(old)))
    upsert(url, path, old, all_items)
    point(prefix)
    read = "/collections/" + alias
    baseline = verify(url, read, old, q)["top"]
    assert baseline == top(scores(clean, q))
    if sample:
        sample("before")
    start_all = start()
    changes = [i for i in all_items if old[i] != clean[i]]
    if method == "ordered":
        plan = schedule([scores(old, q)], [scores(clean, q)])
        assert not plan["excluded"] and all(len(g) == 1 for g in plan["groups"])
        seq = [g[0] for g in plan["groups"]]
        changes = seq + sorted(set(changes) - set(seq))
    setup = start() - start_all
    start_write = start()
    if method == "alias":
        shadow = make(prefix + "_new")
        upsert(url, shadow, clean, all_items)
        point(prefix + "_new", True)
    else:
        for i in range(0, len(changes), 32):
            upsert(url, path, clean, changes[i : i + 32])
    write = start() - start_write
    end = verify(url, read, clean, q)
    assert end["top"] == baseline
    total = start() - start_all
    if sample:
        sample("after")
    # Extra diagnostic replay, outside timing. Observe each completed batch, not internal writes.
    bad = []
    if method != "alias":
        upsert(url, path, old, changes)
        state = list(old)
        for i in range(0, len(changes), 32):
            batch = changes[i : i + 32]
            upsert(url, path, clean, batch)
            for j in batch:
                state[j] = clean[j]
            items = verify(url, read, tuple(state), q)["top"]
            if set(items) != set(baseline):
                bad.append([i + len(batch), items])
    return dict(
        method=method,
        prepare_ms=1000 * setup,
        write_ms=1000 * write,
        verify_ms=1000 * (total - write - setup),
        total_ms=1000 * total,
        points_written=len(old) if method == "alias" else len(changes),
        observed_bad_boundaries=bad,
        top=end["top"],
    )


def conflict_case(url):
    """Check both possible single-item orders. Publish the alternative via an alias."""
    old, clean, _, model = tables("click", 1)
    queries = [quant(model[x]) for x in (1638, 3113)]
    plan = schedule([scores(old, q) for q in queries], [scores(clean, q) for q in queries])
    methods = [recommend(plan, complete=True, shadow=shadow)["mode"] for shadow in (False, True)]
    assert methods == ["STOP", "SWITCH"]
    (cycle,) = [g for g in plan["groups"] if len(g) > 1]
    assert cycle == [446, 3712]
    name = "conflict_" + uuid4().hex
    alias = name + "_read"
    for label, table in [(name, old), (name + "_next", clean)]:
        path = "/collections/" + label
        call(url, path, method="PUT", payload={"vectors": {"size": 8, "distance": "Dot"}})
        upsert(url, path, table, list(range(len(table))))
    path = "/collections/" + name
    call(
        url,
        "/collections/aliases",
        method="POST",
        payload={"actions": [{"create_alias": {"collection_name": name, "alias_name": alias}}]},
    )

    def positions(table):
        return [verify(url, "/collections/" + alias, table, q)["top"] for q in queries]

    start = positions(old)
    states = {}
    for key in cycle:
        mixed = list(old)
        mixed[key] = clean[key]
        upsert(url, path, clean, [key])
        states[str(key)] = positions(tuple(mixed))
        upsert(url, path, old, [key])
        assert positions(old) == start
    call(
        url,
        "/collections/aliases",
        method="POST",
        payload={
            "actions": [
                {"delete_alias": {"alias_name": alias}},
                {"create_alias": {"collection_name": name + "_next", "alias_name": alias}},
            ]
        },
    )
    end = positions(clean)
    assert start == end
    for i, key in enumerate(cycle):
        assert [
            j
            for j, (x, y) in enumerate(zip(start, states[str(key)], strict=True))
            if set(x) != set(y)
        ] == [i]
    return dict(
        owner=1,
        queries=[1638, 3113],
        cycle=cycle,
        without_shadow=methods[0],
        with_shadow=methods[1],
        initial=start,
        first_write=states,
        after_switch=end,
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, help="Save a new measurement to an unused path")
    parser.add_argument("--verify-conflict", action="store_true")
    args = parser.parse_args()
    if args.verify_conflict:
        with qdrant_container() as url:
            print(json.dumps(conflict_case(url), indent=2))
        return
    old, clean, _, model = tables("click", 161)
    q = quant(model[3712])
    rows = []
    names = ["id", "ordered", "alias"]
    with qdrant_container() as url:
        for i in range(6):
            for name in names[i % 3 :] + names[: i % 3]:
                r = test_case(url, name, old, clean, q)
                assert [e[0] for e in r["observed_bad_boundaries"]] == (
                    [32, 64, 96] if name == "id" else []
                )
                rows.append(r)
                print(name, round(r["total_ms"], 2), flush=True)
    med = {
        k: round(statistics.median(r["total_ms"] for r in rows if r["method"] == k), 2)
        for k in names
    }
    print(med)
    data = dict(
        image=IMAGE,
        scope="one fixed clean query, 4096 points, batches of 32, start with old collection. Includes plan, updates and full final check. Excludes initial model training and extra diagnostic replay.",
        owner=161,
        query=3712,
        median_ms=med,
        records=rows,
    )
    if args.output:
        with args.output.open("x") as f:
            f.write(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    main()
