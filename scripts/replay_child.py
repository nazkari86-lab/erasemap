"""Entrypoint copied into the minimal Linux reader and the separate publisher."""

from __future__ import annotations

import base64
import json
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

# -I ignores cwd, user site and environment overrides.
sys.path.insert(0, "/runtime")

from erasemap.missing_replay import execute, export, state_bytes
from erasemap.stream_archive import Unverified


def prepare(name: str, start: int) -> dict:
    from erasemap.missing_study import census
    from erasemap.missing_study import prepare as setup

    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        case = setup(root, name, 17, start, 5)
        groups, success, denial = census(case.catalog)
        result = {}
        for key, lost, budget in (
            ("allow", success, 2), ("deny", denial, 5), ("one", success, 1)
        ):
            folder = root / key
            token = export(case.catalog, case.publisher.journal.path, folder, lost, budget)
            result[key] = dict(token=token, files={
                f.name: base64.b64encode(f.read_bytes()).decode() for f in folder.iterdir()
            })
        result["truth"] = base64.b64encode(state_bytes(case.truth)).decode()
        result["groups"] = groups
        return result


def read(token: str) -> dict:
    root = Path("/input")
    # Inspect the actual process, independent of the Docker launch options.
    status = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines())
    interfaces = [p for p in Path("/sys/class/net").iterdir()
                  if p.is_dir() and p.name != "lo"]
    # Some Linux kernels expose disabled tunnel devices even in an empty netns.
    up = [p.name for p in interfaces if int((p / "flags").read_text(), 16) & 1]
    routes = [line.split()[0] for line in Path("/proc/net/route").read_text().splitlines()[1:]
              if line.split()[0] != "lo"]
    ipv6 = [line.split()[-1] for line in Path("/proc/net/if_inet6").read_text().splitlines()
            if line.split()[-1] != "lo"] if Path("/proc/net/if_inet6").exists() else []
    if (os.getuid() != 65534 or int(status["CapEff"], 16) or int(status["NoNewPrivs"]) != 1
            or up or routes or ipv6
            or not all(os.statvfs(p).f_flag & os.ST_RDONLY for p in ("/", root, "/runtime"))):
        raise RuntimeError("The execution environment differs from the isolation contract")
    for name in ("har_v1.csv.gz", "emg_v1.csv.gz", "missing_study.py"):
        if (Path("/runtime/erasemap") / name).exists():
            raise RuntimeError("Unexpected publisher asset")
    for path in ("/history", "/publisher", "/source", "/var/run/docker.sock"):
        if Path(path).exists():
            raise RuntimeError("Unexpected mount")
    try:
        result = execute(root, token)
    except Unverified as exc:
        return dict(status="rejected", reason=str(exc))
    plan = result.plan
    return dict(
        status="exact" if plan else "refused",
        state=base64.b64encode(state_bytes(result.state)).decode() if result.state else None,
        versions=plan.releases if plan else [], pieces=plan.pieces if plan else [],
        steps=plan.work if plan else 0, blocks=result.meter.blocks,
        data_bytes=result.meter.block_bytes, model_bytes=result.meter.state_bytes,
    )


if __name__ == "__main__":
    if sys.argv[1] == "prepare":
        print(json.dumps(prepare(sys.argv[2], int(sys.argv[3]))))
    else:
        print(json.dumps(read(sys.argv[2])))
