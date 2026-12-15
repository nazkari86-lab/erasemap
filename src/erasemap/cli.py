"""Command line entry point for the focused EraSeMap release."""

import argparse
import json
import sys

from erasemap.live_stores_cli import add_live_stores_command
from erasemap.publication import recommend, schedule


def main(argv=None):
    parser = argparse.ArgumentParser(prog="erasemap")
    commands = parser.add_subparsers(required=True)
    add_live_stores_command(commands)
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
            value = json.load(sys.stdin)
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
    except (KeyError, TypeError, ValueError, OSError) as error:
        print(str(error), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
