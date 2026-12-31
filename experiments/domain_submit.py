"""Candidate side only. A reviewer can keep the exhaustive oracle offline."""

import argparse
import json
import sys
from hashlib import sha256
from pathlib import Path

from erasemap.domains import plan
from erasemap.live_stores import _load_unique


def predict(raw):
    cases = json.loads(raw, object_pairs_hook=_load_unique)
    return dict(cases_sha256=sha256(raw).hexdigest(), plans=[plan(**c) for c in cases])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", type=Path)
    parser.add_argument("--out", type=Path, help="Write a new UTF-8 file instead of stdout")
    args = parser.parse_args()
    try:
        with args.cases.open("rb") as stream:
            raw = stream.read(4_000_001)
        if len(raw) > 4_000_000:
            raise ValueError("Input too large")
        data = (json.dumps(predict(raw), separators=(",", ":")) + "\n").encode()
        if args.out is None:
            sys.stdout.buffer.write(data)
        else:
            with args.out.open("xb") as stream:
                stream.write(data)
            print(sha256(data).hexdigest(), args.out)
    except (OSError, ValueError, TypeError, OverflowError, RecursionError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
