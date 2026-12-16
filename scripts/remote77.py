"""Optional check against original GitHub archives while they remain available."""

import argparse
import io
import json
import subprocess
import zipfile

from scripts.audit_bank77 import REPORTS, SEEDS, require, sha
from scripts.verify77 import load

API = "repos/nazkari86-lab/erasemap/actions/"


def archive(raw, name, record, path):
    require("sha256:" + sha(raw) == record["zip"], "Archive digest")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        require(z.namelist() == [name], "Unexpected contents")
        require(z.getinfo(name).file_size < 2_000_000, "Large member")
        member = z.read(name)
    require(sha(member) == record["file"] and member == path.read_bytes(), "Report digest")


def check(run, name, record, path, member):
    def api(endpoint):
        return subprocess.check_output(["gh", "api", API + endpoint], timeout=75)

    data = json.loads(api(f"runs/{int(run)}/artifacts"))
    [item] = [i for i in data["artifacts"] if i["name"] == name]
    require(not item["expired"], "Original artifact expired")
    require(
        item["id"] == record["id"] and item["digest"] == record["zip"], "Unexpected remote artifact"
    )
    archive(api(f"artifacts/{int(item['id'])}/zip"), member, record, REPORTS / path)
    print("OK", run, path, flush=True)


def records():
    audit = load("audit.json")
    for key, item in audit["files"].items():
        yield audit["run"], "bank-" + key, item, key + ".json", "result.json"
    for i in SEEDS:
        key = f"refit-{i}"
        item = load(f"matched/job-{i}.json")
        yield item["run"], "bank-" + key, item, "matched/" + key + ".json", "result.json"
    item = load("flags/job-71.json")
    yield item["run"], "bank-refit-71", item, "flags/refit-71.json", "result.json"
    item = load("fixed-job.json")
    yield item["run"], "fixed-bank", item, "fixed-linux.json", "fixed-linux.json"
    if not (REPORTS / "transition-job.json").exists():
        raise ValueError("Missing transition manifest")
    item = load("transition-job.json")
    yield item["run"], "transition-bank", item, "transition-linux.json", "transition-linux.json"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", help="Select the relative report path")
    args = parser.parse_args()
    checked = 0
    for fields in records():
        if args.only and fields[3] != args.only:
            continue
        check(*fields)
        checked += 1
    require(checked > 0, "No reports selected")
