"""Recalculate coverage, schedules and counters without a model or a network connection."""

import json
from collections import Counter, defaultdict
from math import ceil
from statistics import median

from scripts.audit_bank77 import ROOT, require, sha, unique
from scripts.verify77 import load

BASE = ROOT / "benchmark/reads"


def read(name):
    return json.loads((BASE / name).read_bytes(), object_pairs_hook=unique)


def summary(records):
    require(bool(records), "Empty report")
    cols = list(zip(*records, strict=True))
    x = sorted(cols[-1])
    return dict(
        queries=len(x),
        raw=sum(cols[2]),
        ties=sum(cols[3]),
        full=77 * len(x),
        pending=sum(77 - c for c in cols[1]),
        radius=sum(cols[-2]),
        selected=sum(x),
        median=median(x),
        p95=x[ceil(0.95 * len(x)) - 1],
        maximum=x[-1],
        none=x.count(0),
    )


def audit(doc, platform, seed):
    require(doc["platform"] == platform and doc["round"] == 6761683, "Scope")
    require(
        len(doc["trials"]) == 3 and len(doc["legacy"]) == (3 if platform == "mac" else 0), "Series"
    )
    require(doc["features"] == load(f"fixed-{platform}.json")["info"]["bank"]["sha256"], "Inputs")
    labels = load("source.json")["train_labels"]
    result = {}
    for name in ("trials", "legacy"):
        if not doc[name]:
            continue
        all_rows = []
        for t, trial in enumerate(doc[name]):
            if name == "trials":

                def draw(field, n, t=t):
                    return sorted(
                        range(n), key=lambda index: sha(f"{seed}/{t}/{field}/{index}".encode())
                    )

                first = {}
                for idx in draw("drop", 10003):
                    first.setdefault(labels[idx], idx)
                removed = [first[i] for i in range(77)]
                order = draw("write", 77)
                expected = {i: (1 + r % 76, None) for r, i in enumerate(draw("query", 3080))}
            else:
                prior = load("transition-mac.json")["trials"][t]
                order = prior["orders"]["restricted"]
                removed = load("fixed-mac.json")["trials"][t]["removed"]
                expected = {i: (c, int(a != b)) for i, c, a, _, b in prior["sample"]}
            require(trial["writes"] == order and trial["removed"] == removed, "Changed schedule")
            for row in trial["records"]:
                require(len(row) == 6 and all(type(v) is int for v in row), "Record shape")
                i, cut, raw, tie, base, calls = row
                require(i in expected and expected.pop(i) in ((cut, None), (cut, raw)), "Sampling")
                require(
                    raw in (0, 1) and tie in (0, 1) and 0 <= calls <= base <= 77 - cut, "Impossible"
                )
                all_rows.append(row)
            require(not expected, "Missing queries")
        result[name] = summary(all_rows)
    return result


def paired_errors(trials):
    """Compare each question once, excluding ambiguous matches across repeated trials."""
    early, late = defaultdict(list), defaultdict(list)
    for trial in trials:
        for i, cut, error, *_ in trial["records"]:
            if cut <= 19:
                early[i].append(error)
            elif cut >= 58:
                late[i].append(error)
    return Counter(
        (early[i][0], late[i][0])
        for i in early.keys() & late.keys()
        if len(early[i]) == len(late[i]) == 1
    )


def check():
    pulse = read("pulse.json")
    require(
        pulse["round"] == 6761683 and pulse["randomness"] == sha(bytes.fromhex(pulse["signature"])),
        "Draw mismatch",
    )
    pins = read("summary.json")
    expected = {
        "protocol.txt",
        "pulse.json",
        "linux.json",
        "mac.json",
        "sqlite.json",
        "linux-job.json",
    }
    require(set(pins["digests"]) == expected, "Incomplete file set")
    for file, checksum in pins["digests"].items():
        require(sha((BASE / file).read_bytes()) == checksum, "Changed " + file)
    for platform in ("mac", "linux"):
        doc = read(platform + ".json")
        data = audit(doc, platform, pulse["randomness"])
        pairs = paired_errors(doc["trials"])
        require(pairs == {(1, 0): 32, (0, 1): 5, (1, 1): 1, (0, 0): 529}, "Paired errors")
        print(
            f"{platform} · только в начале / только в конце / дважды / ни разу — "
            f"{pairs[1, 0]} / {pairs[0, 1]} / {pairs[1, 1]} / {pairs[0, 0]}"
        )
        require(data == pins[platform], "Changed metrics")
        run = data["trials"]
        print(
            f"{platform} · {run['queries']} запросов. Расхождений напрямую {run['raw']}. "
            f"Прочитано новых векторов {run['selected']} из {run['pending']}."
        )
    require(read("mac.json")["trials"] == read("linux.json")["trials"], "Different host records")
    job = read("linux-job.json")
    require(
        job["file"] == pins["digests"]["linux.json"]
        and job["run"] == 51935852761
        and job["commit"] == "6196805f3d41046cd21beab25686a6ca0326805f",
        "Linux job",
    )


if __name__ == "__main__":
    check()
