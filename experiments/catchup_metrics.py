"""Aggregate correlated historical comparisons with their true denominators."""

from __future__ import annotations

import argparse
from typing import Any

from erasemap.catchup_study import SCHEMA
from erasemap.neural_state import SEEDS
from erasemap.proof_bundle import canonical_json
from experiments.run_catchup import PROTOCOL, REPORT, check_costs
from experiments.run_continuation import BASE, compare, read_json
from experiments.run_stream import DATASETS, ORACLE


def summarize(report: dict[str, Any]) -> dict[str, Any]:
    cases = report["cases"]
    expected = [(d, seed, start) for d in DATASETS for seed in SEEDS for start in range(8)]
    if (report["schema"] != SCHEMA
            or [(c["dataset"], c["seed"], c["start"]) for c in cases] != expected):
        raise ValueError("Missing, duplicate or reordered series")
    rows = []
    for case in cases:
        if len(case["rounds"]) != 5:
            raise ValueError("Missing target")
        for t, r in enumerate(case["rounds"], 1):
            sources = r["sources"]
            if (r["round"] != t or [s["source"] for s in sources] != list(range(t))
                    or any(case[k] != r[k] for k in ("seed", "start", "dataset"))
                    or r["subsets"] != 2**t or not r["diminishing_returns"]
                    or not r["old_pin_admitted_old_state"] or not r["journal_rollback_rejected"]
                    or not r["pooled_exact"] or not all(
                        s["exact"] and s["rejected"] and s["remaining_changes"] == 0
                        and s["stale_rows"] > 0 and s["payload_bytes"] > 0 for s in sources
                    )):
                raise ValueError("Incomplete evidence")
            if not (0 <= r["pooled"] <= r["best_two"] <= r["best_single"]
                    == min(s["steps"] for s in sources) <= r["steps"]):
                raise ValueError("Inconsistent costs")
            rows.append(r)
    result: dict[str, Any] = {}
    for dataset in (*DATASETS, "all"):
        targets = [r for r in rows if dataset == "all" or r["dataset"] == dataset]
        groups = {}
        for age in range(6):
            pairs = [(r, s) for r in targets for s in r["sources"]
                     if not age or r["round"] - s["source"] == age]
            margins = [min(s["replay_steps"], r["steps"]) - s["steps"] for r, s in pairs]
            groups[str(age) if age else "all"] = dict(
                pairs=len(pairs), direct=sum(s["steps"] for _, s in pairs),
                sequential=sum(s["replay_steps"] for _, s in pairs),
                full=sum(r["steps"] for r, _ in pairs),
                better_baseline=sum(min(s["replay_steps"], r["steps"]) for r, s in pairs),
                wins=sum(m > 0 for m in margins), ties=margins.count(0),
                losses=sum(m < 0 for m in margins),
                old_labels_identical=sum(s["changes"] == 0 for _, s in pairs),
                stale_rows_range=[f(s["stale_rows"] for _, s in pairs) for f in (min, max)],
            )
        result[dataset] = dict(
            by_lag=groups, releases=len(targets), subsets=sum(r["subsets"] for r in targets),
            latest=sum(r["sources"][-1]["steps"] for r in targets),
            best_single=sum(r["best_single"] for r in targets),
            best_two=sum(r["best_two"] for r in targets),
            pooled=sum(r["pooled"] for r in targets),
            extra_archive_wins=[
                [r[k] for k in ("dataset", "seed", "start", "round")] for r in targets
                if r["pooled"] < r["best_single"]
            ],
            max_pool_bytes=max(sum(s["payload_bytes"] for s in r["sources"]) for r in targets),
        )
    return result


def main() -> None:
    import gzip
    from hashlib import sha256
    from pathlib import Path

    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--oracle", type=Path, required=True)
    cli.add_argument("--write", type=Path)
    args = cli.parse_args()
    report = read_json(REPORT)
    if (report["protocol"] != sha256(PROTOCOL.read_bytes()).hexdigest()
            or report["torch"] != sha256(gzip.decompress(ORACLE.read_bytes())).hexdigest()):
        raise ValueError("Different protocol or reference")
    check_costs(report, read_json(args.oracle))
    data = summarize(report)
    if args.write:
        with args.write.open("xb") as output:
            output.write(canonical_json(data) + b"\n")
    else:
        compare(data, read_json(BASE / "results/catchup-metrics-v1.json"))
    print(data["all"]["by_lag"]["all"])


if __name__ == "__main__":
    main()
