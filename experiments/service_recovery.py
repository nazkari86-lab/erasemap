"""Exercise real PostgreSQL and Redis with disposable instances only.

No external URL arguments. PostgreSQL uses a private Unix socket. Redis uses
a private socket with TCP disabled. The fixture never leaves the machine.
"""

import json
import os
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote

import psycopg
import redis

from erasemap.continuation import Cohort
from erasemap.live_stores import Store, StoreError, execute, inspect, prepare
from scripts.audit_bank77 import require


@contextmanager
def servers(folder):
    pg = folder / "postgres"
    sock = folder / "cache.sock"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PG", "REDIS"))}

    def run(*args):
        subprocess.run(args, check=True, stdout=subprocess.DEVNULL, env=env, timeout=45)

    run(
        "initdb",
        "-U",
        "tester",
        "--auth-local=trust",
        "--auth-host=reject",
        "--no-locale",
        "-E",
        "UTF8",
        "-D",
        pg,
    )
    run(
        "pg_ctl",
        "-D",
        pg,
        "-l",
        folder / "postgres.log",
        "-o",
        f"-k {folder} -c listen_addresses=''",
        "-w",
        "start",
    )
    try:
        with subprocess.Popen(
            [
                "redis-server",
                "--port",
                "0",
                "--unixsocket",
                sock,
                "--unixsocketperm",
                "700",
                "--dir",
                folder,
                "--save",
                "",
                "--appendonly",
                "no",
            ],
            stdout=subprocess.DEVNULL,
            env=env,
        ) as process:
            try:
                for _ in range(100):
                    if sock.exists() or process.poll() is not None:
                        break
                    time.sleep(0.05)
                require(process.poll() is None and sock.exists(), "Redis failed to start")
                base = "postgresql://tester@/"
                suffix = "?host=" + quote(str(folder), safe="")
                yield (
                    base + "postgres" + suffix,
                    base + "archive" + suffix,
                    "unix://" + str(sock),
                    run,
                )
            finally:
                process.terminate()
                try:
                    process.wait(8)
                except subprocess.TimeoutExpired:
                    process.kill()
    finally:
        run("pg_ctl", "-D", pg, "-w", "-m", "fast", "stop")


def trial(folder):
    rows = [
        (i, str(p), json.dumps(x))
        for i, (p, x) in enumerate((p, x) for p, data in Cohort.load().people.items() for x in data)
    ]
    controls = [r for r in rows if r[1] != "1"]
    require(len(rows) == 6969 and len(controls) == 6622, "Unexpected cohort")
    with servers(folder) as (url, restored, cache, run), redis.Redis.from_url(cache) as client:

        def stores(pg, prefix):
            return (
                Store("events", "postgresql", pg, "public.events", "owner", "", True),
                Store("cache", "redis", cache, "", "", prefix + "event:{subject}", True),
            )

        live = stores(url, "")
        copy = stores(restored, "archive:")
        with psycopg.connect(url, autocommit=True) as conn:
            version = conn.info.server_version
            conn.execute("CREATE DATABASE archive")
            conn.execute("CREATE TABLE events(id INT PRIMARY KEY, owner TEXT, reading TEXT)")
            with conn.cursor().copy("COPY events FROM STDIN") as c:
                for row in rows:
                    c.write_row(row)
        for _, owner, value in rows:
            if owner in ("1", "3"):
                client.rpush("event:" + owner, value)
        expected = client.lrange("event:3", 0, -1)
        backups = {k: client.dump(k) for k in ("event:1", "event:3")}
        path = folder / "old.pgdump"
        run("pg_dump", "--format=custom", "--file", path, "--dbname", url)
        old = prepare(live, "1")
        require(not old["unavailable_stores"], "Preflight failed")
        client.lset("event:1", 0, "changed")
        try:
            execute(live, "1", old["plan_digest"])
        except StoreError as exc:
            require("Plan changed" in str(exc), "Unexpected refusal")
        else:
            raise ValueError("Stale plan accepted")
        client.lset("event:1", 0, rows[0][2])
        counts = []

        def check(pair, connection, records):
            prefix = "archive:" if pair is copy else ""
            status = inspect(pair, "1")
            counts.append([s["count"] for s in status["stores"]])
            with psycopg.connect(pair[0].location) as conn:
                require(
                    conn.execute("SELECT * FROM events ORDER BY id").fetchall() == records,
                    "PostgreSQL mismatch",
                )
            require(connection.lrange(prefix + "event:3", 0, -1) == expected, "Other cache changed")
            require(
                connection.lrange(prefix + "event:1", 0, -1)
                == [x.encode() for _, o, x in records if o == "1"],
                "Target cache mismatch",
            )

        def erase(pair):
            plan = prepare(pair, "1")
            result = execute(pair, "1", plan["plan_digest"])
            require([r.get("deleted") for r in result["changes"]] == [347, 1], "Partial write")

        check(live, client, rows)
        erase(live)
        check(live, client, controls)
        run("pg_restore", "--exit-on-error", "--dbname", restored, path)
        with redis.Redis.from_url(copy[1].location) as archive:
            for k, v in backups.items():
                archive.restore("archive:" + k, 0, v)
            check(copy, archive, rows)
            erase(copy)
            check(copy, archive, controls)
        check(live, client, controls)
        require(counts == [[347, 1], [0, 0], [347, 1], [0, 0], [0, 0]], "Wrong cycle")
        return dict(
            postgres_version=version,
            redis_version=client.info("server")["redis_version"],
            psycopg=psycopg.__version__,
            redis_py=redis.__version__,
            stages=["before", "deleted", "isolated_restore", "deleted_again", "live_recheck"],
            columns=["postgres_rows", "redis_keys"],
            counts=counts,
            preserved_rows=len(controls),
            preserved_redis_list_items=len(expected),
            stale_plan_rejected=True,
        )


if __name__ == "__main__":
    with TemporaryDirectory(prefix="esm-", dir="/tmp") as work:
        directory = Path(work)
        result = trial(directory)
    require(not directory.exists(), "Cleanup failed")
    print(json.dumps(dict(**result, temporary_directory_removed=True), indent=2))
