"""Hardware-specific observation, not a performance guarantee."""

import argparse
import json
from pathlib import Path
from statistics import median

from erasemap.catalog import quant
from erasemap.transition import tables
from experiments.run_qdrant_switch import test_case
from scripts.qdrant_container import IMAGE, _docker, qdrant_container


def measure(method, old, clean, query):
    log = {}
    identity = []

    def sample(key):
        raw = _docker(
            "exec",
            identity[0],
            "sh",
            "-c",
            "cat /sys/fs/cgroup/memory.current /sys/fs/cgroup/memory.peak && du -sk /qdrant/storage",
        )
        current, peak, allocated, _ = raw.split()
        log[key] = dict(
            container_bytes=int(current), peak_bytes=int(peak), disk_bytes=int(allocated) * 1024
        )

    with qdrant_container(identity=identity) as url:
        r = test_case(url, method, old, clean, query, sample)
    if [s[0] for s in r["observed_bad_boundaries"]] != ([32, 64, 96] if method == "id" else []):
        raise ValueError("Unexpected transition")
    return dict(
        **r, **log, raw_vectors_at_switch=len(old) * 8 * 4 * (2 if method == "alias" else 1)
    )


def summarize(rows):
    result = {}
    for key in ["id", "ordered", "alias"]:
        subset = [x for x in rows if x["method"] == key]
        result[key] = {
            m: median([x["after"][m] for x in subset])
            for m in ("container_bytes", "peak_bytes", "disk_bytes")
        }
        result[key]["median_ms"] = round(median([x["total_ms"] for x in subset]), 2)
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--write", type=Path)
    opts = cli.parse_args()
    old, clean, _, m = tables("click", 161)
    methods = ["id", "ordered", "alias"]
    rows = []
    for i in range(3):
        for key in methods[i:] + methods[:i]:
            rows.append(measure(key, old, clean, quant(m[3712])))
            print(key, rows[-1]["after"], flush=True)
    stats = summarize(rows)
    print(stats)
    if opts.write:
        with opts.write.open("x") as f:
            json.dump(
                dict(image=IMAGE, owner=161, query=3712, medians=stats, runs=rows), f, indent=2
            )
            f.write("\n")
