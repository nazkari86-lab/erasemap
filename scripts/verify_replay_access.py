"""Count replay training inputs against the permissions of the final generation."""

import argparse
import json
from collections.abc import Iterable, Iterator
from itertools import chain, product
from pathlib import Path

from scripts.verify_catchup_cost import block_sizes, generations

ROOT = Path(__file__).resolve().parents[1]
Block = tuple[int, int]
Routes = list[list[Block]]
Layout = list[list[int]]


def advance(old: Routes, new: Routes, layout: Layout) -> tuple[list[Block], int]:
    """Return one block per learning call and the number of checkpoints loaded."""
    depths = [0] * len(old)
    for shard, depth in layout:
        if not (0 <= shard < len(old) and 0 < depth <= len(old[shard])):
            raise ValueError(f"Invalid source checkpoint: {(shard, depth)}")
        if old[shard][:depth] == new[shard][:depth]:
            depths[shard] = max(depths[shard], depth)

    inputs = []
    for route, depth in zip(new, depths, strict=True):
        inputs.extend(route[depth:])
    return inputs, sum(depth > 0 for depth in depths)


def count_rows(
    inputs: Iterable[Block], sizes: dict[Block, int], allowed: set[int]
) -> tuple[int, int]:
    total = forbidden = 0
    for block in inputs:
        total += sizes[block]
        if block[0] not in allowed:
            forbidden += sizes[block]
    return total, forbidden


def pairs(history: list[Routes], layouts: list[Layout], sizes: dict[Block, int]) -> Iterator[dict]:
    steps = [advance(history[i], history[i + 1], layout)[0] for i, layout in enumerate(layouts)]
    for target in range(1, len(history)):
        new = history[target]
        allowed = {owner for route in new for owner, _ in route}
        full_rows = sum(sizes[block] for route in new for block in route)
        for source in range(target):
            old, layout = history[source], layouts[source]
            # A repeated block counts on every update, always under the final target's rules.
            sequential = chain.from_iterable(steps[source:target])
            seq_rows, seq_forbidden = count_rows(sequential, sizes, allowed)
            direct, eligible_used = advance(old, new, layout)
            direct_rows, direct_forbidden = count_rows(direct, sizes, allowed)
            revoked_files = sum(
                any(owner not in allowed for owner, _ in old[shard][:depth])
                for shard, depth in layout
            )
            yield {
                "source": source,
                "target": target,
                "seq_rows": seq_rows,
                "seq_forbidden": seq_forbidden,
                "direct_rows": direct_rows,
                "direct_forbidden": direct_forbidden,
                "full_rows": full_rows,
                "eligible_used": eligible_used,
                "revoked_files": revoked_files,
            }


def calculate() -> list[dict]:
    protocol = json.loads((ROOT / "benchmark/stream-v1.json").read_text(encoding="utf-8"))
    archive = ROOT / "benchmark/results/resilience-v1.json"
    layouts = {}
    for case in json.loads(archive.read_text(encoding="utf-8"))["cases"]:
        key = case["dataset"], case["seed"], case["start"]
        if key in layouts:
            raise ValueError(f"Duplicate source case: {key}")
        layouts[key] = [
            case["rounds"][i]["methods"]["planned_xor"]["layout"] for i in range(protocol["rounds"])
        ]

    results = []
    for dataset in sorted(protocol["datasets"], key=lambda d: d["key"]):
        name = dataset["key"]
        sizes = block_sizes(dataset)
        for seed, start in product(sorted(protocol["seeds"]), sorted(protocol["starts"])):
            history = generations(dataset["train"], start, protocol["rounds"])
            for metrics in pairs(history, layouts[name, seed, start], sizes):
                results.append({"dataset": name, "seed": seed, "start": start, **metrics})
    if len(results) != 720:
        raise ValueError(f"Expected 720 generation pairs, found {len(results)}")
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    payload = json.dumps(calculate(), indent=2) + "\n"
    with args.output.open("x", encoding="utf-8") as output:
        output.write(payload)


if __name__ == "__main__":
    main()
