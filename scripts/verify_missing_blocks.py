"""Enumerate missing training blocks and minimum replay costs for archived layouts."""

import argparse
import hashlib
import json
from itertools import combinations
from pathlib import Path

from scripts.verify_catchup_cost import block_sizes, generations

BENCHMARK = Path(__file__).resolve().parents[1] / "benchmark"
Block = tuple[int, int]
Routes = list[list[Block]]
Layout = list[list[int]]
Plan = tuple[int, set[Block]]


def eligible_prefixes(archived: Routes, current: Routes, layout: Layout) -> list[int]:
    lengths = [0] * len(current)
    for shard, length in layout:
        if length <= len(current[shard]) and archived[shard][:length] == current[shard][:length]:
            lengths[shard] = max(lengths[shard], length)
    return lengths


def replay_plans(
    history: list[Routes], layouts: list[Layout], target: int, costs: dict[Block, int]
) -> dict[str, list[Plan]]:
    current = history[target]
    prefixes = [eligible_prefixes(history[j], current, layouts[j]) for j in range(target)]
    plans: dict[str, list[Plan]] = {"latest": [], "single": [], "pair": [], "all": []}
    for size in range(target + 1):
        for subset in combinations(range(target), size):
            covered: set[Block] = set()
            steps = 0
            for shard, route in enumerate(current):
                length = max((prefixes[j][shard] for j in subset), default=0)
                covered.update(route[:length])
                steps += sum(costs[block] for block in route[length:])

            plan = (steps, covered)
            if not subset or subset == (target - 1,):
                plans["latest"].append(plan)
            if size <= 1:
                plans["single"].append(plan)
            if size <= 2:
                plans["pair"].append(plan)
            plans["all"].append(plan)

    # The first plan covering every missing block minimizes replay for that policy.
    for options in plans.values():
        options.sort(key=lambda plan: plan[0])
    return plans


def loss_group(blocks: list[Block], k: int, plans: dict[str, list[Plan]]) -> dict:
    counts = dict.fromkeys(plans, 0)
    totals = {"single_steps": 0, "pair_steps": 0, "all_steps": 0}
    records = []
    for missing in combinations(blocks, k):
        minima = []
        for name, options in plans.items():
            best = next((steps for steps, covered in options if covered.issuperset(missing)), None)
            minima.append(best)
            if best is not None:
                counts[name] += 1
                if name != "latest":
                    totals[f"{name}_steps"] += best
        records.append([missing, *minima])
    digest = hashlib.sha256(json.dumps(records, separators=(",", ":")).encode()).hexdigest()
    return {"k": k, "cases": len(records), **counts, **totals, "digest": digest}


def verify() -> list[dict]:
    stream = json.loads((BENCHMARK / "stream-v1.json").read_text(encoding="utf-8"))
    resilience = json.loads((BENCHMARK / "results/resilience-v1.json").read_text(encoding="utf-8"))
    layouts = {
        (case["dataset"], case["seed"], case["start"]): [
            r["methods"]["planned_xor"]["layout"] for r in case["rounds"]
        ]
        for case in resilience["cases"]
    }
    cases = []
    for dataset in sorted(stream["datasets"], key=lambda d: d["key"]):
        key = dataset["key"]
        costs = {block: 2 * ((rows + 31) // 32) for block, rows in block_sizes(dataset).items()}
        for seed in sorted(stream["seeds"]):
            for start in sorted(stream["starts"]):
                history = generations(dataset["train"], start, stream["rounds"])
                for target in range(1, len(history)):
                    plans = replay_plans(history, layouts[key, seed, start], target, costs)
                    blocks = [block for route in history[target] for block in route]
                    cases.append(
                        {
                            "dataset": key,
                            "seed": seed,
                            "start": start,
                            "target": target,
                            "groups": [loss_group(blocks, k, plans) for k in range(3)],
                        }
                    )
    return cases


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    cases = verify()
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(cases, output, indent=2)
        output.write("\n")


if __name__ == "__main__":
    main()
