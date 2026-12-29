"""Download just the nine pinned public GitHub Actions artifacts into an empty directory."""

import argparse
import hashlib
import io
import json
import subprocess
from pathlib import Path
from zipfile import ZipFile

PROJECT = "nazkari86-lab/erasemap"
RUNS = {
    52566633464: ("6edf522681d9b9241e5a7e1c5a134fc6b79eecd7", ("single", "topics")),
    52567471781: ("45fb24eaaa803d1c091b556895fd33446da931d2", ("early",)),
}


REPEAT = 52594288235
HEAD = "27fbd9c821b26f10d1ee22f9e353dcdddc888bea"
RUNS[REPEAT] = (HEAD, ("single", "topics", "early"))


def api(path):
    return subprocess.check_output(["gh", "api", f"repos/{PROJECT}/actions/{path}"], timeout=90)


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def decode(item, run, zipped):
    checksum = digest(zipped)
    check(item["digest"] == "sha256:" + checksum, "Artifact checksum")
    check(
        item["workflow_run"]["head_sha"] == RUNS[run][0] and item["workflow_run"]["id"] == run,
        "Unexpected source",
    )
    with ZipFile(io.BytesIO(zipped)) as data:
        check(sorted(data.namelist()) == ["refit.json", "repair.json"], "Unexpected files")
        check(all(0 < e.file_size < 4_000_000 for e in data.infolist()), "Invalid report size")
        files = {name: data.read(name) for name in data.namelist()}
    source = dict(
        run=run,
        id=item["id"],
        created=item["created_at"],
        digest=checksum,
        sha=RUNS[run][0],
        files={name: digest(raw) for name, raw in files.items()},
    )
    files["source.json"] = (json.dumps(source, indent=2) + "\n").encode()
    return files


def collect(out, repeat=False):
    prefix = "repeat" if repeat else "random"
    manifests = {}
    for run, (revision, modes) in RUNS.items():
        if (run == REPEAT) != repeat:
            continue
        source = json.loads(api(f"runs/{run}"))
        check(
            source["head_sha"] == revision and source["run_attempt"] == 1,
            "Revision or attempt changed",
        )
        check(source["status"] == "completed", "Training not finished")
        items = json.loads(api(f"runs/{run}/artifacts"))["artifacts"]
        expected = {f"{prefix}-{m}-{seed}" for m in modes for seed in (13, 37, 71)}
        check(
            len(items) == len(expected) and {a["name"] for a in items} == expected,
            "Incomplete trial",
        )
        manifests[run] = items
    out.mkdir(exist_ok=False)
    for run, items in manifests.items():
        for item in items:
            values = decode(item, run, api(f"artifacts/{item['id']}/zip"))
            dest = out / item["name"]
            dest.mkdir()
            for name, raw in values.items():
                (dest / name).write_bytes(raw)
            print(dest.name, item["digest"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--repeat", action="store_true")
    args = parser.parse_args()
    collect(args.output, args.repeat)
