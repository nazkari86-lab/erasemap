"""Reconstruct draws, labels, schedules and scores from the two published CPU runs."""

import argparse
import json
import math
import re
from pathlib import Path

from erasemap.replay_audit import compare
from experiments.rollback_budget import schedule
from scripts.audit_bank77 import REPORTS, ROOT, canonical, metrics, require, sha, unique
from scripts.collect_random77 import HEAD, REPEAT

D = ROOT / "benchmark/random77"
MAIN = (
    "dc87fec3fff10d70768476863a1f2030929bf3e4965c16be564f5239db7f60c5",
    "d6c3c802fff22f921fa71ab1ab04e8d247aec98f2fd78d2a3408018baf5518dc",
    "b08da5d827a44e5009373cfd5af016cce7e31298936f2eb6e722616a4b2bb197",
)
EARLY = (
    "b9fef62cd62985b6e02d7f6590846867dd64da9474349c16b24f880e98264b4b",
    "bcd0d1aab8690e04bb8dc3e94cac0535c19ee535bd2b73340afc04331593d1dc",
    "9317055936f249e5a29fcf1fbaf949d88d8ef3456b14a3f3b04526ca38a91b14",
)
SEEDS = (13, 37, 71)
MODES = ("single", "topics", "early")


def read(path):
    return json.loads(path.read_bytes(), object_pairs_hook=unique)


def pulse(early, authenticate=False):
    p = D / ("early.json" if early else "pulse.json")
    number = 6771061 if early else 6771052
    pinned = (
        "a0c11b848f1da506c549b57aacc653b8e4dba2a9792b23860c56dad1471cb761"
        if early
        else "e982e5aa1d3b19fc8b899caf127fa0935b9b0c1d2e58100dd0a8292d0bb4957b"
    )
    require(sha(p.read_bytes()) == pinned, "Wrong beacon file")
    data = read(p)
    require(data["round"] == number, "Round")
    if authenticate:
        from scripts.verify_pulse import authenticate as verify_beacon

        verify_beacon(data, number)
    return data


def design(seed, mode):
    require(seed in SEEDS and mode in MODES, "Unplanned condition")
    labels, prefix, batches = schedule(seed)
    early = mode == "early"
    draw = pulse(early)
    salt = draw["randomness"]
    order = sorted(
        prefix if early else range(10003),
        key=lambda j: (sha(f"random77/{salt}/{seed}/{mode}/{j}".encode()), j),
    )
    selected = (
        [next(j for j in order if labels[j] == k) for k in range(77)]
        if mode == "topics"
        else order[:1]
    )
    keep = set(range(10003)) - set(selected)
    cleaned = [[j for j in b if j in keep] for b in batches]
    first = next(i for i, row in enumerate(cleaned) if row != batches[i])
    checkpoint = (first // 32) * 32 if first < 504 else 504 + ((first - 504) // 32) * 32
    future = sorted(
        keep.intersection(prefix), key=lambda i: sha(f"continuation/{seed}/{i}".encode())
    )[:32]
    code, draw_code, protocol = EARLY if early else MAIN
    require(
        sha((D / ("early.md" if early else "protocol.md")).read_bytes()) == protocol, "Protocol"
    )
    prior = read(REPORTS / f"refit-{seed}.json")["common"]
    common = {
        k: prior[k]
        for k in (
            "init",
            "corpus",
            "labels",
            "names",
            "pins",
            "tokens",
            "original",
            "prefix",
            "suffix",
            "train",
            "test",
            "train_counts",
            "overlap_ids",
            "overlap_norm",
            "max_tokens",
            "trainable",
            "prefix_steps",
            "suffix_steps",
        )
    }
    common.update(
        round=draw["round"],
        randomness=salt,
        excluded=selected,
        schedule=canonical(cleaned),
        old_schedule=canonical(batches),
        continuation=future,
        first=first,
        cut=checkpoint,
        empty=[i for i, row in enumerate(cleaned) if not row],
        code=code,
        draw_code=draw_code,
        protocol=protocol,
        original_trainer=prior["code"],
        in_prefix=len(set(prefix) - keep),
    )
    require(len(future) == 32 and not set(future).intersection(selected), "Continuation exposure")
    require(all(0 <= i < 10003 for i in keep) and len(keep) == 10003 - len(selected), "Repeated ID")
    return common, batches, cleaned


def diff(a, b):
    return sum(x != y for x, y in zip(a["pred"], b["pred"], strict=True))


def provenance(folder, mode, repeat=False):
    src = read(folder / "source.json")
    run, head = (
        (52567471781, "45fb24eaaa803d1c091b556895fd33446da931d2")
        if mode == "early"
        else (52566633464, "6edf522681d9b9241e5a7e1c5a134fc6b79eecd7")
    )
    if repeat:
        run, head = REPEAT, HEAD
    require((src["run"], src["sha"]) == (run, head), "Wrong run or revision")
    require(
        type(src["id"]) is int and src["id"] > 0 and re.fullmatch("[0-9a-f]{64}", src["digest"]),
        "Artifact ID or digest",
    )
    hashes = {name: sha((folder / name).read_bytes()) for name in ("repair.json", "refit.json")}
    require(src["files"] == hashes, "Altered CPU reports")
    return src


def score(folder, seed, mode, repeat=False):
    src = provenance(folder, mode, repeat)
    expected, full, cleaned = design(seed, mode)
    cut = expected["cut"]
    reports = [read(folder / f"{arm}.json") for arm in ("repair", "refit")]
    a, b = reports
    if repeat:
        expected.update(code=EARLY[0], draw_code=EARLY[1])
        technical = a["technical"]
        require(
            technical == b["technical"]
            and technical["trainer"]
            == sha((ROOT / "experiments/repeat77.py").read_bytes())
            == "ff7cf09809c19155e19fd0f5152bcdbce04d62d842a233b828e8d26621d14ce9"
            and technical["protocol"]
            == sha((D / "repeat.md").read_bytes())
            == "b16f29651ffb2f14ae9a524a03ba02c5c5aae040fe2fcc0ef077fcfff719b0b1"
            and technical["threads"] == technical["interop"] == 1
            and technical["cpu"],
            "Wrong repeat controls",
        )
    else:
        require(all("technical" not in rep for rep in reports), "Not a primary trial")
    for r, arm in zip(reports, ("repair", "refit"), strict=True):
        require((r["mode"], r["seed"], r["arm"]) == (mode, seed, arm), "Mismatched run")
        c = r["common"]
        require(canonical(c) == canonical(expected), "Training inputs or draw changed")
        phases = {"prefix_cost": full[:cut], "fit": cleaned[cut:]}
        if arm == "repair":
            phases["old_cost"] = full[cut:]
        for field, rows in phases.items():
            secs = r[field]["seconds"]
            require(
                type(secs) in (float, int)
                and math.isfinite(secs)
                and secs >= 0
                and (not rows or secs > 0),
                "Invalid time",
            )
            require(
                r[field]["exposures"] == sum(map(len, rows))
                and r[field]["steps"] == sum(map(bool, rows)),
                "Work accounting",
            )
        for field in ["coverage", "base_coverage"] if arm == "repair" else ["coverage"]:
            cv = r[field]
            require(
                cv["layers"] == 12
                and cv["tensors"] == 201
                and 100_000_000 < cv["changed"] <= 109_541_453,
                "Frozen layer",
            )
    check = compare(a, b)
    require(a["environment"] == b["environment"], "Different stacks")
    require(
        a["now"]["weights"] == a["stale_now"]["weights"]
        and a["stale_now"]["optimizer"] == a["original"]["optimizer"]
        and a["now"]["logits"] == a["stale_now"]["logits"]
        and a["stale_now"]["pred"] == a["now"]["pred"],
        "Control not isolated",
    )
    require(a["stale_next"]["weights"] != a["stale_now"]["weights"], "Continuation missing")
    gap = a["stale_gap"]
    require(type(gap) in (int, float) and math.isfinite(gap) and gap >= 0, "Non-finite logit delta")
    require(
        gap == 0 or a["next"]["logits"] != a["stale_next"]["logits"], "Inconsistent logit delta"
    )
    require(gap != 0 or a["next"]["pred"] == a["stale_next"]["pred"], "Inconsistent labels")
    require(a["stale_now"]["optimizer"] != a["now"]["optimizer"], "Absent optimizer control")
    require(a["coverage"] == b["coverage"] or check["status"] != "MATCH", "Coverage mismatch")
    out = {}
    y = expected["labels"]
    for k in ["original", "now", "next", "stale_now", "stale_next"]:
        state = a[k]
        result = metrics(y, state["pred"])
        require(result["correct"] == state["correct"], "Test sum")
        for name in ("weights", "optimizer", "logits"):
            require(len(state[name]) == 64 and len(bytes.fromhex(state[name])) == 32, "Bad hash")
        out[k] = {key: value for key, value in result.items() if key != "errors"}
    return dict(
        source=src,
        seed=seed,
        mode=mode,
        draw=expected["round"],
        dropped=expected["excluded"],
        in_prefix=expected["in_prefix"],
        first=expected["first"],
        cut=cut,
        replay=a["fit"]["steps"],
        exposures=a["fit"]["exposures"],
        refit=b["prefix_cost"]["steps"] + b["fit"]["steps"],
        old_checkpoint_replay=628 - (504 if expected["first"] >= 504 else 0),
        full_seconds=round(b["prefix_cost"]["seconds"] + b["fit"]["seconds"], 5),
        replay_seconds=a["fit"]["seconds"],
        changed=diff(a["now"], a["original"]),
        stale=diff(a["next"], a["stale_next"]),
        stale_logit_delta=a["stale_gap"],
        without_matches=metrics(y, a["now"]["pred"], expected["overlap_ids"])["correct"],
        comparison=check,
        metrics=out,
    )


def audit(root, repeat=False):
    prefix = "repeat" if repeat else "random"
    report = []
    for mode in MODES:
        for seed in SEEDS:
            result = score(root / f"{prefix}-{mode}-{seed}", seed, mode, repeat)
            print(
                mode,
                seed,
                result["comparison"]["status"],
                result["first"],
                result["replay"],
                result["metrics"]["now"]["correct"],
                result["changed"],
                result["stale"],
            )
            report.append(result)
    require(len({r["source"]["id"] for r in report}) == len(report), "Reused artifact")
    return report


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--signatures", action="store_true")
    cli.add_argument("--write", action="store_true")
    cli.add_argument("--draws-only", action="store_true")
    cli.add_argument("--repeat", action="store_true")
    cli.add_argument(
        "--verify-archive",
        action="store_true",
        help="Verify the exact primary archive, including the four recorded failures.",
    )
    cli.add_argument("--folder", type=Path, default=D)

    args = cli.parse_args()
    if args.verify_archive and (args.repeat or args.draws_only):
        cli.error("The archive-only mode requires all nine primary pairs.")
    if args.signatures:
        for extra in (False, True):
            pulse(extra, True)
    if args.draws_only:
        for name in MODES:
            for s in SEEDS:
                c, _, _ = design(s, name)
                print(name, s, c["excluded"][:2], c["in_prefix"], c["first"], c["cut"], c["empty"])
    else:
        results = audit(args.folder, args.repeat)
        summary = args.folder / ("repeat.json" if args.repeat else "summary.json")
        if args.write:
            with summary.open("x") as dest:
                json.dump(results, dest, allow_nan=False, separators=(",", ":"))
                dest.write("\n")
        else:
            require(canonical(results) == canonical(read(summary)), "Summary mismatch")
        failed = [(r["mode"], r["seed"]) for r in results if r["comparison"]["status"] != "MATCH"]
        print(f"State matches: {len(results) - len(failed)}/{len(results)}. Unconfirmed: {failed}")
        if args.repeat:
            require(
                sha(summary.read_bytes())
                == "111d5ee5cddae1031dd9683088d04cdc11b4869700b4912a10eb7b91019ec728",
                "Repeat evidence changed",
            )
        if args.verify_archive:
            require(
                sha(summary.read_bytes())
                == "d55e4f24434647da8ee51ceff1cc55c03b7e444e36f1e682f4b270c82f990883",
                "Primary evidence changed",
            )
            print("Archive integrity verified. This does not confirm the four mismatches.")
        elif failed:
            raise SystemExit(3)
