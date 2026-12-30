"""Replay Google ClusterData2011_2 with synthetic groups. Never infer site identity."""

import argparse
import csv
import gzip
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path
from urllib.request import urlopen

from erasemap import domains, rollback

URL = "https://storage.googleapis.com/clusterdata-2011-2/machine_events/part-00000-of-00001.csv.gz"
DIGEST = "16cfec99fd35336c955ade9ea0b6da3e781660d6cabd6c33409af2c10a4e27f3"
OUTPUT = Path(__file__).resolve().parents[1] / "benchmark/domains/google.json"


def history(raw):
    data = gzip.decompress(raw)
    if sha256(data).hexdigest() != DIGEST:
        raise ValueError("Unexpected machine trace")
    rows = [(int(t), m, int(k)) for t, m, k, *_ in csv.reader(data.decode("ascii").splitlines())]
    population = {m for t, m, k in rows if t == 0 and k == 0}
    order = sorted(population, key=lambda m: sha256(("domain-trace/" + m).encode()).digest())
    groups = [order[i : i + 6] for i in range(0, len(order) - 5, 6)]
    assignment = {m: j for j, group in enumerate(groups) for m in group}
    counters = Counter(
        events=len(rows),
        initial=len(population),
        groups=len(groups),
        unassigned=len(population) % 6,
        unique=len({m for _, m, _ in rows}),
    )
    active = set()
    masks = Counter()
    prev = -1
    for t, m, k in rows:
        if t < prev or k not in (0, 1, 2) or ((m in active) != (k != 0)):
            raise ValueError("Unexpected ordering or state transition")
        prev = t
        if k == 0:
            active.add(m)
        if k != 1:
            continue
        active.remove(m)
        counters["remove"] += 1
        if m not in assignment:
            counters["outside_initial_groups"] += 1
            continue
        counters["included"] += 1
        masks[tuple(n in active for n in groups[assignment[m]])] += 1
    return dict(counters), masks


def assess(masks):
    hist = [1] * 20
    p = domains.plan(hist, [[4, 4], [3, 3], [2, 2]], 1, [1] * 3)
    flat = rollback.plan(hist, [4, 4, 3, 3, 2, 2], 4)
    # Same total slots but only an individual host loss is provisioned.
    single = rollback.plan(hist, [4, 4, 3, 3, 2, 2], 1)
    layouts = {
        "nested": [host for zone in p["servers"] for host in zone],
        "flat_four": flat["servers"],
        "flat_one": single["servers"],
    }
    outcomes = {}
    for name, hosts in layouts.items():
        target = [max([0] + [t for host in hosts for t in host if t <= k]) for k in range(20)]
        for shock in (False, True):
            report = Counter()
            for mask, count in masks.items():
                for zone in range(3) if shock else (-1,):
                    live = [ok and h // 2 != zone for h, ok in enumerate(mask)]
                    # A completely unavailable pair counts as a lost zone.
                    covered = sum(not any(live[i : i + 2]) for i in (0, 2, 4)) <= 1
                    copies = {t for h, row in enumerate(hosts) if live[h] for t in row}
                    got = [max([0] + [t for t in copies if t <= k]) for k in range(20)]
                    if covered and name == "nested" and got != target:
                        raise ValueError("Within-budget promise broken")
                    report["patterns"] += count
                    report["out_of_budget"] += count * int(not covered)
                    report["shortfall_patterns"] += count * int(got != target)
                    report["shortfall_in_budget"] += count * int(covered and got != target)
                    report["saved"] += count * sum(got)
                    report["requests"] += count * 20
                    report["shortfalls"] += count * sum(
                        a < b for a, b in zip(got, target, strict=True)
                    )
            outcomes[name + ("_plus_zone" if shock else "")] = dict(report)
    return outcomes


def replay(raw):
    totals, masks = history(raw)
    return dict(
        source=URL,
        sha256_decompressed=DIGEST,
        counts=totals,
        masks={"".join(map(str, map(int, k))): v for k, v in sorted(masks.items())},
        outcomes=assess(masks),
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--trace", type=Path)
    parser.add_argument("--download", action="store_true")
    args = parser.parse_args()
    if args.trace:
        print(json.dumps(replay(args.trace.read_bytes()), indent=2))
        return
    saved = json.loads(OUTPUT.read_bytes())
    if args.download:
        with urlopen(URL, timeout=30) as f:
            if saved != replay(f.read(1000000)):
                raise ValueError("Trace changed")
    masks = {tuple(bool(int(v)) for v in k): n for k, n in saved["masks"].items()}
    if (
        any(len(k) != 6 for k in masks)
        or sum(masks.values()) != saved["counts"]["included"]
        or assess(masks) != saved["outcomes"]
    ):
        raise ValueError("Outcome mismatch")
    print(saved["counts"])


if __name__ == "__main__":
    main()
