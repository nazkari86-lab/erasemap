"""Run separate publisher and tightly scoped readers on a pinned local Python image."""

from __future__ import annotations

import argparse
import base64
import json
import re
import shutil
import subprocess
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZipFile

import erasemap
from erasemap.resilient_replay import PACK
from erasemap.stream_data import load_data
from scripts.verify_recovery_offline import docker_architecture
from scripts.verify_recovery_receipt import digest

BASE = Path(__file__).resolve().parents[1]
IMAGE = "sha256:cad9a2c871761c413caa6fdd6441c783451e740a48aaeba60ae62a8b53525ef6"
ARCHIVE = "1f0c490622bcde1e637a4cb3df01e51cee98b7f6c2bcaf9e5cc6081750c2c055"
TAG = "erasemap-python:dev28"
CORE = """__init__ pcug_domain multiview_verifier cdc proof_bundle ridge_state temporal
continuation neural_state neural_replay stream_data stream_archive checkpoint_placement
stream_layout resilient_replay release_journal restricted_replay missing_replay""".split()
WHEELS = {
    "arm64": {
        "cffi*cp314-cp314-*.whl":
            "58acb8ab8e295e6c5ea12f888cbb13cf21511ef2a3303a23f4325c29d17fe5c1",
        "cryptography-*.whl":
            "07949c449a1abcf60d1ee6e88956d89404c7df3c8258f46589e912988e551987",
    },
    "amd64": {
        "cffi*cp314-cp314-*.whl":
            "b0431303acaea1089ad4b3e9ce4e6518193def1118d4073ca848635ee4ea2e96",
        "cryptography-*.whl":
            "82148ec5bddac30b51a5b3c1945075f896fa022cb93f8e4a01e9f6ee95292c5f",
    },
}
PARSER = "b727414169a36b7d524c1c3e31839a521725078d7b2ff038656844266160a992"
ERRORS = {
    "pin": "Request or anchor changed",
    "extra": "Unexpected or missing disclosure",
    "signature": "Invalid archive signature",
    "block": "Training block changed",
}
FLAGS = ["--pull=never", "--network=none", "--read-only", "--user=65534:65534",
         "--cap-drop=ALL", "--security-opt=no-new-privileges", "--pids-limit=16",
         "--memory=512m", "--cpus=1"]


def docker(*args: str) -> str:
    return subprocess.check_output(["docker", *args], timeout=100, text=True).strip()


def image(kit: Path) -> None:
    if not docker("image", "ls", "-q", TAG):
        tar = kit / "images/replay-python.tar"
        if digest(tar) != ARCHIVE:
            raise ValueError("Wrong Python image")
        docker("load", "-i", str(tar))
    if docker("image", "inspect", "--format", "{{.Id}}", TAG) != IMAGE:
        raise ValueError("Unexpected Docker image. No local tag overwritten.")


def runtime(kit: Path, root: Path, arch: str) -> None:
    wheels = kit / "wheelhouse" / ("linux-arm64" if arch == "arm64" else "linux-x64")
    reader = root / "reader"
    package = reader / "erasemap"
    package.mkdir(parents=True)
    for pattern, pin in {**WHEELS[arch], "pycparser-*.whl": PARSER}.items():
        path, = wheels.glob(pattern)
        if digest(path) != pin:
            raise ValueError("Unexpected binary dependency")
        with ZipFile(path) as z:
            z.extractall(reader)
    source = Path(erasemap.__file__).parent
    for name in CORE:
        shutil.copyfile(source / f"{name}.py", package / f"{name}.py")
    shutil.copyfile(Path(__file__).with_name("replay_child.py"), reader / "run.py")
    publisher = root / "publisher"
    shutil.copytree(reader, publisher)
    for name in ("stream_study.py", "restricted_study.py", "missing_study.py",
                 "emg_v1.csv.gz", "har_v1.csv.gz"):
        shutil.copyfile(source / name, publisher / "erasemap" / name)
    for path in root.rglob("*"):
        path.chmod(0o755 if path.is_dir() else 0o644)


def validate_config(info: dict, mounts: dict[str, Path]) -> None:
    host = info["HostConfig"]
    if (info["Config"]["User"] != "65534:65534" or host["NetworkMode"] != "none"
            or not host["ReadonlyRootfs"] or host["Privileged"] or host.get("CapAdd")
            or not {"ALL", "CAP_ALL"}.intersection(host["CapDrop"])
            or "no-new-privileges" not in host["SecurityOpt"]
            or len(info["Mounts"]) != len(mounts)
            or not all(m["Type"] == "bind" and not m["RW"]
                       and m["Destination"] in mounts
                       and Path(m["Source"]).resolve() == mounts[m["Destination"]].resolve()
                       for m in info["Mounts"])):
        raise RuntimeError("Unexpected Docker configuration")


def launch(root: Path, arch: str, command: list[str], folder: Path | None = None) -> dict:
    name = "erasemap-read-" + uuid4().hex
    mounts = {"/runtime": root / ("publisher" if folder is None else "reader")}
    extra = []
    if folder is None:
        extra += ["--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=64m,mode=1777"]
    else:
        mounts["/input"] = folder
    for target, path in mounts.items():
        extra += ["--mount", f"type=bind,source={path.resolve()},target={target},readonly"]
    cid = docker("create", "--name", name, "--platform", "linux/" + arch, *FLAGS, *extra,
                 IMAGE, "python", "-IB", "/runtime/run.py", *command)
    try:
        info, = json.loads(docker("inspect", cid))
        if folder is not None:
            validate_config(info, mounts)
        result = docker("start", "-a", cid)
        if docker("inspect", "--format", "{{.State.ExitCode}}", cid) != "0":
            raise ValueError("Worker failed")
        return json.loads(result)
    finally:
        docker("rm", "-f", cid)


def examine(root: Path, arch: str, prepared: dict, test: dict,
            fault: str = "", *, name: str) -> dict:
    source = prepared[name]
    token = source["token"]
    if fault == "pin":
        token = "0" * 64
    with TemporaryDirectory(dir=root) as tmp:
        folder = Path(tmp)
        folder.chmod(0o755)
        for file, value in source["files"].items():
            if not re.fullmatch(r"journal\.db|request\.json|[a-z]+-[0-9-]+(?:\.bin)?", file):
                raise ValueError("Invalid export path")
            path = folder / file
            path.write_bytes(base64.b64decode(value, validate=True))
            path.chmod(0o644)
        # Check actual disclosure outside the worker against the precomputed plan.
        required = ({f"state-{j}-{s}-{k}.bin" for j, s, k in test["pieces"]}
                    | {f"block-{a}-{b}.bin" for a, b in test["blocks"]})
        if required != {p.name for p in folder.glob("*.bin")}:
            raise ValueError("Publisher disclosed the wrong files")
        obj = json.loads((folder / "request.json").read_bytes())
        if obj["missing"] != test["missing"] or obj["limit"] != test["limit"]:
            raise ValueError("Different missing blocks or budget")
        if fault == "extra":
            (folder / "undeclared.bin").write_bytes(b"control")
        if fault in ("signature", "block"):
            path = (folder / "signature-0" if fault == "signature"
                    else next(folder.glob("block-*.bin")))
            content = path.read_bytes()
            path.write_bytes(bytes([content[0] ^ 1]) + content[1:])
        result = launch(root, arch, ["read", token], folder)
    if fault:
        if result != dict(status="rejected", reason=ERRORS[fault]):
            raise ValueError("Fault did not trigger expected check")
        return result
    raw = result.pop("state")
    if test["status"] == "exact":
        actual = base64.b64decode(raw, validate=True)
        if len(actual) != 4 * PACK.size or actual != base64.b64decode(prepared["truth"]):
            raise ValueError("Wrong recovered model or optimizer")
    elif raw is not None:
        raise ValueError("Unexpected release")
    if result != {k: v for k, v in test.items() if k not in ("missing", "limit")}:
        raise ValueError("Unexpected recovery trace")
    return {**test, "pin": token, "state_sha256": sha256(actual).hexdigest() if raw else None}


def run_case(root: Path, arch: str, case: dict, controls: bool) -> dict:
    name, start = case["dataset"], case["start"]
    prepared = launch(root, arch, ["prepare", name, str(start)])
    if prepared["groups"] != case["groups"]:
        raise ValueError("Different planner results on Linux")
    allow, deny = case["tests"]
    yes = examine(root, arch, prepared, allow, name="allow")
    no = examine(root, arch, prepared, deny, name="deny")
    extra = {}
    if len(allow["versions"]) == 2:
        refused = {**deny, "missing": allow["missing"], "limit": 1}
        extra["single"] = examine(root, arch, prepared, refused, name="one")
    if controls:
        extra["controls"] = {f: examine(root, arch, prepared, allow, f, name="allow")
                             for f in ERRORS}
    return dict(dataset=name, seed=17, start=start, target=5,
                deleted=load_data(name).events(start), allowed=yes, denied=no, **extra)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kit", default=BASE, type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--example", action="store_true")
    args = parser.parse_args()
    kit = args.kit.resolve()
    if args.output.exists():
        parser.error("Specify a new output file")
    arch = docker_architecture()
    image(kit)
    data = json.loads((BASE / "benchmark/results/missing-v1.json").read_bytes())
    if data["protocol"] != digest(BASE / "benchmark/missing-v1.json"):
        raise ValueError("Wrong protocol")
    cases = [c for c in data["cases"] if c["target"] == 5 and c["seed"] == 17
             and (not args.example or (c["dataset"], c["start"]) == ("har", 1))]
    expected = [("har", 1)] if args.example else [
        (name, start) for name in ("emg", "har") for start in range(8)]
    if [(c["dataset"], c["start"]) for c in cases] != expected:
        raise ValueError("Incomplete isolation study")
    results = []
    with TemporaryDirectory(prefix="erasemap-reader-") as tmp:
        root = Path(tmp)
        runtime(kit, root, arch)
        for case in cases:
            example = (case["dataset"], case["start"]) == ("har", 1)
            results.append(run_case(root, arch, case, example))
            print(case["dataset"], case["start"], "OK", flush=True)
    report = dict(schema="erasemap.isolation.v1", protocol=data["protocol"], arch=arch,
                  image=IMAGE, options=FLAGS, cases=results)
    with args.output.open("x", encoding="utf-8") as out:
        json.dump(report, out, indent=2)
        out.write("\n")


if __name__ == "__main__":
    main()
