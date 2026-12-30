"""Command line entry point for the focused EraSeMap release."""

import argparse
import json
import sys
from pathlib import Path

from erasemap import bounded, domains, inventory, predictions, rollback
from erasemap.checkpoint_files import command as checkpoint_restore
from erasemap.cpu_profile import differences, host
from erasemap.divert import command as divert
from erasemap.live_stores import _load_unique
from erasemap.live_stores_cli import add_live_stores_command
from erasemap.overlay import prefix_merge, resolve
from erasemap.publication import recommend, schedule
from erasemap.replay_audit import command as replay_audit
from erasemap.robust import balls, protected


def domain_checkpoints(args):
    data = json.load(sys.stdin, object_pairs_hook=_load_unique)
    base = {"zones", "zone_failures", "host_failures"}
    if isinstance(data, dict) and set(data) == base | {"histogram"}:
        result = domains.plan(**data)
    elif isinstance(data, dict) and set(data) == base | {"intervals"}:
        result = domains.windows(**data)
    else:
        raise ValueError("Expected zones, zone_failures, host_failures and histogram or intervals")
    print(json.dumps(result))
    return 3 if result.get("feasible") is False else 0


def checkpoints(args):
    data = json.load(sys.stdin, object_pairs_hook=_load_unique)
    if not isinstance(data, dict) or set(data) != {"histogram", "slots", "failures"}:
        raise ValueError("Expected histogram, slots and failures")
    print(json.dumps(rollback.plan(**data)))
    return 0


def filter_restored(args):
    data = json.load(sys.stdin, object_pairs_hook=_load_unique)
    if not isinstance(data, dict) or set(data) != {"prefix", "patches", "deleted", "n", "k"}:
        raise ValueError("Expected prefix, patches, deleted, n and k")
    if not all(
        type(data[name]) is list and all(type(row) is list and len(row) == 2 for row in data[name])
        for name in ("prefix", "patches")
    ):
        raise ValueError("Expected arrays of [distance, id] pairs")
    result = prefix_merge(**data)
    if result is None:
        print(json.dumps(dict(status="NEED_MORE")))
        return 3
    print(json.dumps(dict(status="OK", results=result)))
    return 0


def serve(args):
    data = json.load(sys.stdin, object_pairs_hook=_load_unique)
    if args.require_reference and not args.bounded:
        raise ValueError("--require-reference requires --bounded")
    if args.bounded:
        result = bounded.resolve(data, require_reference=args.require_reference)
    else:
        result = resolve(data)
    print(json.dumps(result))
    return 0


def regions(args):
    value = json.load(sys.stdin, object_pairs_hook=_load_unique)
    required = {"old", "clean", "queries"}
    if not isinstance(value, dict) or not required <= value.keys() <= required | {"k", "check"}:
        raise ValueError("Expected old, clean, queries, optional k and check")
    plan = balls(value["old"], value["clean"], value["queries"], value.get("k", 5), args.radius)
    new = value.get("check", [])
    if not isinstance(new, list):
        raise ValueError("Expected a list of queries")
    result = [protected(plan, q) for q in new]
    mode = "ABSTAIN" if plan["excluded"] or None in result else "WITHIN_TESTED_BALLS"
    print(
        json.dumps(
            dict(scope="exact_dot_product_atomic_groups", mode=mode, plan=plan, checks=result)
        )
    )
    return 3 if mode == "ABSTAIN" else 0


def cpu_check(args):
    if not args.paths:
        print(json.dumps(host()))
        return 0
    if len(args.paths) != 2:
        raise ValueError("Supply either zero paths or two CPU profiles")

    def read(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f, object_pairs_hook=_load_unique)

    result = differences(*(read(p) for p in args.paths))
    print(json.dumps(result))
    return 0 if result["status"] == "PROFILE_MATCH" else 3


def main(argv=None):
    parser = argparse.ArgumentParser(prog="erasemap")
    commands = parser.add_subparsers(required=True)
    add_live_stores_command(commands)
    audit = commands.add_parser("prediction-changes", help="Compare labeled CSV by test ID")
    audit.add_argument("before", type=Path)
    audit.add_argument("after", type=Path)
    audit.add_argument("--explain", action="store_true", help="Explain the result in Russian")
    audit.set_defaults(handler=predictions.command)
    commands.add_parser(
        "checkpoints", help="Place checkpoints with a storage quota for each server"
    ).set_defaults(handler=checkpoints)
    commands.add_parser(
        "domain-checkpoints", help="Protect rollback against simultaneous zone and host outages"
    ).set_defaults(handler=domain_checkpoints)
    restore = commands.add_parser(
        "restore-checkpoint", help="Copy a verified pre-deletion checkpoint to a new path"
    )
    restore.add_argument("--root", required=True, type=Path)
    restore.add_argument("--output", required=True, type=Path)
    restore.add_argument("--cutoff", required=True, type=int)
    restore.set_defaults(handler=checkpoint_restore)
    files = commands.add_parser(
        "inventory", help="Compare a folder of offline SQLite copies with configured tables"
    )
    files.add_argument("folder", type=Path)
    files.add_argument("--config", type=Path, required=True)
    files.set_defaults(handler=inventory.command)
    cpu = commands.add_parser(
        "cpu-profile", help="Show CPU model and flags or compare two saved profiles"
    )
    cpu.add_argument("paths", nargs="*")
    cpu.set_defaults(handler=cpu_check)
    replay = commands.add_parser("compare-replay", help="Compare saved repair and refit reports")
    replay.add_argument("repair")
    replay.add_argument("refit")
    replay.add_argument("--explain", action="store_true", help="Explain the result in Russian")
    replay.set_defaults(handler=replay_audit)
    route = commands.add_parser(
        "divert", help="Minimum-cost registered queries to serve from target"
    )
    route.add_argument("--capacity", type=int, default=1)
    route.add_argument("--budget", type=int, default=10000)
    variant = route.add_mutually_exclusive_group()
    variant.add_argument(
        "--frontier", action="store_true", help="Remember only ambiguous query charges"
    )
    variant.add_argument("--stars", action="store_true", help="Exact pivot DP, all k=1 problems")
    route.set_defaults(handler=divert)
    commands.add_parser(
        "filter-restored", help="Filter deleted IDs from an exact ordered snapshot prefix"
    ).set_defaults(handler=filter_restored)
    reader = commands.add_parser(
        "serve", help="Serve new queries against a mixed catalogue using clean replacements"
    )
    reader.add_argument(
        "--bounded", action="store_true", help="Read only competitive clean vectors"
    )
    reader.set_defaults(handler=serve)
    reader.add_argument(
        "--require-reference",
        action="store_true",
        help="With --bounded, require query_ids and a trusted clean_queries table",
    )
    cover = commands.add_parser(
        "regions", help="Plan for balls of exact dot-product queries (JSON)"
    )
    cover.add_argument("--radius", type=int, required=True)
    cover.set_defaults(handler=regions)
    audit = commands.add_parser("schedule", help="Read old, clean and k as JSON from stdin")
    audit.add_argument("--complete", action="store_true", help="All required queries supplied")
    audit.add_argument(
        "--atomic-limit", type=int, default=1, help="Guaranteed simultaneous updates"
    )
    audit.add_argument(
        "--shadow", action="store_true", help="Verified second version and atomic switch available"
    )
    audit.add_argument("--approximate", action="store_true")
    audit.add_argument("--unsynced", action="store_true")
    audit.set_defaults(handler=None)
    args = parser.parse_args(argv)
    try:
        if args.handler is None:
            value = json.load(sys.stdin, object_pairs_hook=_load_unique)
            if not isinstance(value, dict) or not {"old", "clean"} <= set(value) <= {
                "old",
                "clean",
                "k",
            }:
                raise ValueError("Expected old, clean, and optional k")
            result = schedule(value["old"], value["clean"], value.get("k", 5))
            policy = recommend(
                result,
                complete=args.complete,
                atomic_limit=args.atomic_limit,
                shadow=args.shadow,
                exact=not args.approximate,
                consistent=not args.unsynced,
            )
            print(json.dumps(dict(policy=policy, plan=result)))
            return 3 if policy["mode"] == "STOP" else 0
        return args.handler(args)
    except (KeyError, TypeError, ValueError, OSError, RecursionError) as error:
        print(str(error), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
