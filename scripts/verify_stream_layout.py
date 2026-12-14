"""Enumerate turn-zero checkpoint layouts for a uniformly chosen next owner.

Run from the repository root with
    python3 scripts/verify_stream_layout.py --output /tmp/worker-layout.json
"""

import argparse
import csv
import gzip
import hashlib
import json
from collections import Counter
from itertools import combinations
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHARDS = 4
Layout = tuple[tuple[int, int], ...]


def initial_shards(dataset: dict) -> list[list[int]]:
    key = dataset["key"]
    raw = gzip.decompress((ROOT / dataset["path"]).read_bytes())
    if hashlib.sha256(raw).hexdigest() != dataset["sha256"]:
        raise ValueError(f"{key} decompressed SHA-256 mismatch")

    owners = dataset["train"]
    rows = csv.reader(raw.decode("ascii").splitlines())
    if key == "har":
        counts = Counter(int(row[1]) for row in rows if row[0] == "train")
        # The protocol train list excludes owner 30.
        lengths = [counts[owner] // 2 for owner in owners]
    elif key == "emg":
        # Interleaving gesture windows preserves each session's length.
        counts = Counter(int(row[0]) for row in rows if row[1] == "1")
        lengths = [counts[owner] for owner in owners]
    else:
        raise ValueError(f"Unsupported dataset {key}")
    if len(set(owners)) != len(owners) or not all(lengths):
        raise ValueError(f"Duplicate owner or missing first session in {key}")

    work = [2 * ((length + 31) // 32) for length in lengths]
    return [work[shard::SHARDS] for shard in range(SHARDS)]


def score(shards: list[list[int]], layout: Layout) -> tuple[int, int]:
    selected = set(layout)
    saved = fault_saved = 0
    for shard, costs in enumerate(shards):
        prefix = deepest = second = 0
        for position, steps in enumerate(costs):
            # Prefix k = position ends just before this owner. Losing it leaves
            # the previous checkpoint usable until another checkpoint is reached.
            if (shard, position) in selected:
                second, deepest = deepest, prefix
            saved += deepest
            fault_saved += second
            prefix += steps
    return saved, fault_saved


def enumerate_plans(shards: list[list[int]]) -> list[dict]:
    candidates = [(s, k) for s, costs in enumerate(shards) for k in range(1, len(costs))]
    results = []
    for budget in range(9):
        checked = 0
        nominal = robust = None
        # Combinations are lexicographic, so strict improvements keep the first tie.
        for layout in combinations(candidates, budget):
            checked += 1
            saved, fault_saved = score(shards, layout)
            if nominal is None or saved > nominal["saved"]:
                nominal = dict(layout=layout, saved=saved, fault_saved=fault_saved)
            if robust is None or (fault_saved, saved) > (robust["fault_saved"], robust["saved"]):
                robust = dict(layout=layout, saved=saved, fault_saved=fault_saved)
        if not checked:
            raise ValueError(f"No layouts for exact budget {budget}")
        results.append(dict(budget=budget, checked=checked, nominal=nominal, robust=robust))
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    protocol = json.loads((ROOT / "benchmark/stream-v1.json").read_text(encoding="utf-8"))
    if protocol["schema"] != "erasemap.stream.v1":
        raise ValueError("Unsupported stream specification")
    datasets = {data["key"]: data for data in protocol["datasets"]}
    result = {key: enumerate_plans(initial_shards(datasets[key])) for key in ("har", "emg")}
    args.output.write_text(json.dumps(result, separators=(",", ":")) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
