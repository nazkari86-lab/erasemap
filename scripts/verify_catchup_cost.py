"""Recompute catch-up work from stream inputs and source checkpoint positions only."""

import argparse
import csv
import gzip
import hashlib
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHARDS = 4
Block = tuple[int, int]  # (owner, session) uniquely identifies a digest-pinned slice.
Routes = list[list[Block]]


def block_sizes(dataset: dict) -> dict[Block, int]:
    raw = gzip.decompress((ROOT / dataset["path"]).read_bytes())
    if hashlib.sha256(raw).hexdigest() != dataset["sha256"]:
        raise ValueError(f"CSV digest mismatch: {dataset['key']}")
    rows = csv.reader(raw.decode("ascii").splitlines())
    train = set(dataset["train"])
    if dataset["key"] == "emg":
        # Interleaving gestures within a session preserves its size and identity.
        sizes = Counter((int(r[0]), int(r[1])) for r in rows if int(r[0]) in train)
    elif dataset["key"] == "har":
        totals = Counter(int(r[1]) for r in rows if r[0] == "train" and int(r[1]) in train)
        sizes = Counter()
        for owner, n in totals.items():
            sizes[owner, 1] = n // 2
            sizes[owner, 2] = n - n // 2
    else:
        raise ValueError(f"Unknown dataset: {dataset['key']}")
    if set(sizes) != {(owner, session) for owner in train for session in (1, 2)}:
        raise ValueError("Unexpected training sessions")
    return dict(sizes)


def generations(train: list[int], start: int, rounds: int) -> list[Routes]:
    """Generation g contains the surviving blocks after exactly g requests."""
    history = []
    deleted = set()
    arrivals = [(j, 1) for j in range(len(train))]
    for g in range(rounds + 1):
        if g:
            r = g - 1
            deleted.add(train[(start + 7 * r) % len(train)])
            arrivals.extend((j, 2) for j in range(r, len(train), 5))
        routes: Routes = [[] for _ in range(SHARDS)]
        for j, session in arrivals:
            if train[j] not in deleted:
                routes[j % SHARDS].append((train[j], session))
        history.append(routes)
    return history


def cost(old: Routes, new: Routes, layout: list[list[int]], sizes: dict[Block, int]) -> dict:
    prefixes = [0] * SHARDS
    for shard, depth in layout:
        if not (0 <= shard < SHARDS and 0 < depth <= len(old[shard])):
            raise ValueError(f"Invalid source checkpoint: {(shard, depth)}")
        if old[shard][:depth] == new[shard][:depth]:
            prefixes[shard] = max(prefixes[shard], depth)

    survivors = {owner for route in new for owner, _ in route}
    stale = sum(sizes[b] for route in old for b in route if b[0] not in survivors)
    steps = full = 0
    for route, prefix in zip(new, prefixes, strict=True):
        costs = [2 * ((sizes[b] + 31) // 32) for b in route]
        full += sum(costs)
        steps += sum(costs[prefix:])
    return {"stale_rows": stale, "prefixes": prefixes, "steps": steps, "full": full}


def calculate() -> list[dict]:
    protocol = json.loads((ROOT / "benchmark/stream-v1.json").read_text(encoding="utf-8"))
    archive = ROOT / "benchmark/results/resilience-v1.json"
    layouts = {}
    for case in json.loads(archive.read_text(encoding="utf-8"))["cases"]:
        key = case["dataset"], case["seed"], case["start"]
        if key in layouts:
            raise ValueError(f"Duplicate source case: {key}")
        # Each recorded layout belongs to the generation BEFORE that round's deletion.
        layouts[key] = [r["methods"]["planned_xor"]["layout"] for r in case["rounds"]]

    results = []
    for dataset in sorted(protocol["datasets"], key=lambda d: d["key"]):
        name = dataset["key"]
        sizes = block_sizes(dataset)
        for seed in sorted(protocol["seeds"]):
            for start in sorted(protocol["starts"]):
                history = generations(dataset["train"], start, protocol["rounds"])
                placements = layouts[name, seed, start]
                for target in range(1, len(history)):
                    for source in range(target):
                        metrics = cost(history[source], history[target], placements[source], sizes)
                        results.append(
                            {
                                "dataset": name,
                                "seed": seed,
                                "start": start,
                                "source": source,
                                "target": target,
                                **metrics,
                            }
                        )
    if len(results) != 720:
        raise ValueError(f"Expected 720 generation pairs, found {len(results)}")
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.write_text(json.dumps(calculate(), indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
