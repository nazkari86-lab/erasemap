"""Read a pinned packet from stdin, or restore a model in a new private file."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from erasemap.proof_bundle import canonical_json
from erasemap.reader_packet import MAX_PACKET, read_packet


def main() -> None:
    cmd = argparse.ArgumentParser()
    cmd.add_argument("sha256")
    cmd.add_argument("--packet", type=Path)
    cmd.add_argument("--output", type=Path)
    args = cmd.parse_args()
    try:
        if args.packet:
            with args.packet.open("rb") as stream:
                data = stream.read(MAX_PACKET + 1)
        else:
            data = sys.stdin.buffer.read(MAX_PACKET + 1)
        report = canonical_json(read_packet(data, args.sha256))
        if args.output:
            fd = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as file:
                file.write(report)
        else:
            sys.stdout.buffer.write(report)
    except (OSError, ValueError):
        cmd.exit(1, "Check the packet, its SHA-256 and a fresh output path.\n")


if __name__ == "__main__":
    main()
