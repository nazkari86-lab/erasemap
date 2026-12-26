"""Recompute paired warm-query summaries from the archived raw samples, offline."""

import argparse
import json
from math import ceil
from statistics import median

from scripts.audit_bank77 import ROOT, require, sha, unique
from scripts.check_reads import read

BASE = ROOT / "benchmark/latency"
MODES = ["batch", "radius", "project", "resident"]


def load(name):
    return json.loads((BASE / name).read_bytes(), object_pairs_hook=unique)


def metrics(rows):
    out = dict(queries=len(rows), bind_ns=sum(r[2] for r in rows))
    for i, mode in enumerate(MODES, 3):
        times, reads, sizes = zip(*(r[i] for r in rows), strict=True)
        out[mode] = dict(
            median_ns=median(times),
            p95_ns=sorted(times)[ceil(len(rows) * 0.95) - 1],
            total_ns=sum(times),
            reads=sum(reads),
            payload_bytes=sum(sizes),
        )
    return out


def audit(doc, host, ref, original):
    require(doc["host"] == ref["platform"] == host and doc["modes"] == MODES, "Host or methods")
    require(doc["features"] == ref["features"] and ref["round"] == 6761683, "Reference")
    require(len(doc["trials"]) == 3, "Series")
    trials, all_rows = [], []
    for trial, prior, published in zip(
        doc["trials"], ref["trials"], original["trials"], strict=True
    ):
        for key in ("removed", "writes"):
            require(prior[key] == published[key], "Changed schedule")
        records = trial["records"]
        expected = {r[0]: r for r in prior["records"]}
        schedule = {r[0]: r[1] for r in published["records"]}
        require(
            len(records) == len(expected) == len(prior["records"]) == len(schedule) == 3080,
            "Queries",
        )
        previous = 0
        for row in records:
            i, cut, setup, *samples = row
            require(all(type(v) is int for v in row[:3]) and i in expected, "Query ID")
            _, step, _, _, radius, project = expected.pop(i)
            require(schedule[i] == step == cut and previous <= cut <= 76, "Step")
            require(setup > 0 if previous != cut else setup == 0, "Binding")
            previous = cut
            require(0 <= project <= radius <= 77 - cut, "Impossible reads")
            for sample, count in zip(samples, (77 - cut, radius, project, 0), strict=True):
                ns, actual, size = sample
                require(all(type(x) is int for x in sample) and ns > 0, "Time")
                require(
                    actual == count and (size > 0 if count else size == 0), "Read count or bytes"
                )
            require(row[3][2] >= row[4][2] >= row[5][2], "Volume")
        require(trial["build_ns"] > 0 and trial["db_bytes"] > 0, "Database")
        trials.append(
            dict(build_ns=trial["build_ns"], db_bytes=trial["db_bytes"], **metrics(records))
        )
        all_rows.extend(records)
    return dict(trials=trials, pooled=metrics(all_rows))


def calculate():
    files = ["mac.json", "linux.json", "linux-reference.json", "linux-job.json", "protocol.txt"]
    pins = {name: sha((BASE / name).read_bytes()) for name in files}
    job = load("linux-job.json")
    require(
        job["run"] == 51940468899 and job["commit"] == "147f352b325a09e4e96ebf389f16bbaf09e2a664",
        "Job",
    )
    require(job["files"] == {name: pins[name] for name in files[1:3]}, "Artifact files")
    result = dict(digests=pins)
    for host in ("mac", "linux"):
        original = read(host + ".json")
        reference = original if host == "mac" else load("linux-reference.json")
        result[host] = audit(load(host + ".json"), host, reference, original)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    result = calculate()
    if parser.parse_args().write:
        with (BASE / "summary.json").open("x") as out:
            print(json.dumps(result, indent=2), file=out)
    require(result == load("summary.json"), "Latency summary mismatch")
    for host in ("mac", "linux"):
        print(
            host,
            "· медиана, мс",
            *(round(result[host]["pooled"][m]["median_ns"] / 1e6, 3) for m in MODES),
        )
