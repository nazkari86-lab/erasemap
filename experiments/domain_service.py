"""Disposable end-to-end pilot. No credentials, network listeners or user databases."""

import json
from hashlib import sha256
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory

import psycopg
import redis

from erasemap import domains, rollback
from erasemap.checkpoint_files import restore
from erasemap.continuation import TRAIN, Cohort
from erasemap.live_stores import Store, execute, inspect, prepare
from erasemap.neural_state import Network, samples, steps
from experiments.service_recovery import servers
from scripts.audit_bank77 import require
from scripts.domain_oracle import evaluate

TOPOLOGY = dict(zones=[[4, 4], [3, 3], [2, 2]], zone_failures=1, host_failures=[1, 1, 1])


def train(net, records, start=0):
    for person in TRAIN[start:]:
        if person in records:
            net = net.learn(samples(records[person]))
    return net


def build(folder, records, layout):
    net = Network.initialize(17, 0)
    digests = {}
    for t, person in enumerate(TRAIN):
        for z, zone in enumerate(layout):
            for h, points in enumerate(zone):
                if t in points:
                    raw = json.dumps([net.weights, net.velocity], allow_nan=False).encode()
                    digests[t] = sha256(raw).hexdigest()
                    path = folder / str(z) / str(h) / str(t)
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(raw)
        net = net.learn(samples(records[person]))
    return net, digests


def outages(folder, layout, manifest, cutoff):
    """Move files out of the read path for all 12 maximal fault patterns."""
    recovered = set()
    for down in range(3):
        live = [z for z in range(3) if z != down]
        for a, b in product(range(2), repeat=2):
            failed = [
                folder / str(down),
                folder / str(live[0]) / str(a),
                folder / str(live[1]) / str(b),
            ]
            absent = [p.with_name(p.name + ".off") for p in failed]
            for old, new in zip(failed, absent, strict=True):
                old.rename(new)
            try:

                def read(z, h, t):
                    return (folder / str(z) / str(h) / str(t)).read_bytes()

                buffered = domains.read_before(layout, cutoff, read, manifest)
                dest = folder.parent / "candidate.bin"
                output = restore(
                    folder,
                    dest,
                    cutoff,
                    dict(
                        **TOPOLOGY, servers=layout, sha256={str(t): v for t, v in manifest.items()}
                    ),
                )
                streamed = (output["step"], dest.read_bytes() if dest.exists() else None)
                require(streamed == buffered, "Streamed fallback mismatch")
                dest.unlink(missing_ok=True)
                recovered.add(streamed)
            finally:
                for old, new in zip(failed, absent, strict=True):
                    new.rename(old)
    require(len(recovered) == 1, "Outage changed checkpoint")
    t, raw = recovered.pop()
    net = Network.initialize(17, 0) if raw is None else Network(*map(tuple, json.loads(raw)))
    return t, net


def stores(url, cache, prefix):
    return (
        Store("readings", "postgresql", url, "public.readings", "owner", "", True),
        Store("features", "redis", cache, "", "", prefix + "read:{subject}", True),
    )


def reset(run, backup, url, client, blobs, prefix):
    run("pg_restore", "--clean", "--if-exists", "--exit-on-error", "--dbname", url, backup)
    for name, blob in blobs.items():
        client.restore(prefix + name, 0, blob, replace=True)


def purge(pair, person, count):
    who = str(person)
    before = inspect(pair, who)
    counts = [s["count"] for s in before["stores"]]
    require(counts == [count, 1], "Source or restored rows missing")
    p = prepare(pair, who)
    require(not p["unavailable_stores"], "Cannot prepare deletion")
    changes = execute(pair, who, p["plan_digest"])["changes"]
    require([c.get("deleted") for c in changes] == counts, "Partial deletion")
    require([s["count"] for s in inspect(pair, who)["stores"]] == [0, 0], "Residue")


def verify(pair, client, prefix, expected, person):
    with psycopg.connect(pair[0].location) as conn:
        data = conn.execute("SELECT * FROM readings ORDER BY id").fetchall()
    require(data == [row for row in expected if row[1] != str(person)], "Control changed")
    grouped = {}
    for _, owner, value in data:
        grouped.setdefault(int(owner), []).append(value)
    for owner, values in grouped.items():
        require(
            client.lrange(prefix + "read:" + str(owner), 0, -1) == [v.encode() for v in values],
            "Cache control changed",
        )
    return {owner: tuple(tuple(json.loads(v)) for v in values) for owner, values in grouped.items()}


def trial(folder):
    cohort = Cohort.load()
    records = cohort.people
    hist = [1] * len(TRAIN)
    case = dict(histogram=hist, **TOPOLOGY)
    result = domains.plan(**case)
    flat = rollback.plan(hist, [4, 4, 3, 3, 2, 2], 4)
    layout = result["servers"]
    require(evaluate(case, layout) == result["saved"] == 160, "Nested forecast")
    grouped = [flat["servers"][i : i + 2] for i in range(0, 6, 2)]
    require(evaluate(case, grouped) == flat["saved"] == 150, "Flat forecast")
    dirty, manifest = build(folder / "copies", records, layout)
    rows = [
        (i, str(p), json.dumps(r))
        for i, (p, r) in enumerate((p, r) for p in TRAIN for r in records[p])
    ]
    logs = []
    full = sum(steps(len(r)) for r in records.values())
    with servers(folder) as (url, restored, cache, run), redis.Redis.from_url(cache) as client:
        with psycopg.connect(url, autocommit=True) as conn:
            version = conn.info.server_version
            conn.execute("CREATE DATABASE archive")
            conn.execute("CREATE TABLE readings(id INT PRIMARY KEY,owner TEXT,value TEXT)")
            with conn.cursor().copy("COPY readings FROM STDIN") as c:
                for row in rows:
                    c.write_row(row)
        for _, owner, value in rows:
            client.rpush("read:" + owner, value)
        blobs = {"read:" + str(p): client.dump("read:" + str(p)) for p in TRAIN}
        backup = folder / "initial.pgdump"
        run("pg_dump", "--format=custom", "--file", backup, "--dbname", url)
        live, old = stores(url, cache, ""), stores(restored, cache, "old:")
        for i, p in enumerate(TRAIN):
            if i:
                reset(run, backup, url, client, blobs, "")
            count = len(records[p])
            purge(live, p, count)
            retained = verify(live, client, "", rows, p)
            reset(run, backup, restored, client, blobs, "old:")
            purge(old, p, count)
            restored_rows = verify(old, client, "old:", rows, p)
            require(retained == restored_rows, "Restored training set changed")
            t, net = outages(folder / "copies", layout, manifest, i)
            require(t == max([0] + [k for k in result["points"] if k <= i]), "Wrong cutoff")
            clean = train(Network.initialize(17, 0), {k: v for k, v in records.items() if k != p})
            repaired = train(net, restored_rows, t)
            require(repaired == clean and dirty != clean, "Missing or incomplete repair")
            future = samples(cohort.update)
            continued = repaired.learn(future)
            control = clean.learn(future)
            require(continued == control, "Divergence after continuation")
            test = samples(cohort.test)
            require(continued.predict(test) == control.predict(test), "Score drift")
            base = full - steps(count)
            cost = base - sum(steps(len(records[k])) for k in TRAIN[:t])
            flat_t = max([0] + [k for k in flat["points"] if k <= i])
            flat_cost = base - sum(steps(len(records[k])) for k in TRAIN[:flat_t])
            logs.append([p, count, t, base, flat_cost, cost])
        return dict(
            postgres=version,
            redis=client.info("server")["redis_version"],
            scenario="20 independent single deletions, not a sequence",
            maximal_outages_per_request=12,
            verified_recoveries=12 * len(logs),
            test_rows=len(cohort.test),
            continuation_rows=len(cohort.update),
            total_rows=len(rows),
            points=result["points"],
            flat_points=flat["points"],
            columns=[
                "subject",
                "rows",
                "resume",
                "fresh_steps",
                "flat_steps_estimate",
                "nested_steps",
            ],
            trials=logs,
            totals=[sum(r[j] for r in logs) for j in (3, 4, 5)],
        )


if __name__ == "__main__":
    with TemporaryDirectory(dir="/tmp") as tmp:
        print(json.dumps(trial(Path(tmp)), indent=2))
