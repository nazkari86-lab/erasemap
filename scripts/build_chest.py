"""Extract a deterministic CC BY 4.0 derivative from the unmodified UCI 287 zip."""

import argparse
import gzip
import math
from hashlib import sha256
from itertools import groupby
from pathlib import Path
from zipfile import ZipFile

SHA = "0a056f0032e2e06e7af2309998af21bd3bdeee43bb3c0eff877f54e944198eed"
PREFIX = "Activity Recognition from Single Chest-Mounted Accelerometer/"
WINDOW = 208


def features(rows):
    for col in zip(*rows, strict=True):
        avg = sum(col) / WINDOW
        sd = math.sqrt(math.fsum((x - avg) ** 2 for x in col) / WINDOW)
        diff = [abs(x - y) for x, y in zip(col[1:], col[:-1], strict=True)]
        for v in (
            avg - 2048,
            min(col) - 2048,
            max(col) - 2048,
            sd,
            sum(diff) / len(diff),
            max(diff),
        ):
            yield round(max(-1, min(1, v / 2048)) * 10000)


def windows(f):
    points = (tuple(map(int, line.split(b",")[1:])) for line in f if line.strip())
    for label, group in groupby(points, lambda x: x[-1]):
        if label not in range(1, 8):
            continue
        block = []
        for x, y, z, _ in group:
            block.append((x, y, z))
            if len(block) == WINDOW:
                yield (label, *features(block))
                block = []


def build(path):
    if sha256(path.read_bytes()).hexdigest() != SHA:
        raise ValueError("unexpected raw UCI archive")
    text = []
    with ZipFile(path) as archive:
        for i in range(1, 16):
            with archive.open(PREFIX + str(i) + ".csv") as f:
                all_rows = list(windows(f))
            chosen = (
                [all_rows[j * len(all_rows) // 240] for j in range(240)]
                if len(all_rows) > 240
                else all_rows
            )
            text.extend(",".join(map(str, (i, *r))) + "\n" for r in chosen)
            print(i, len(all_rows), len(chosen))
    return "".join(text).encode("ascii")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("zip", type=Path)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--output", type=Path)
    mode.add_argument("--check", type=Path)
    args = p.parse_args()
    raw = build(args.zip)
    print(len(raw), sha256(raw).hexdigest())
    if args.check:
        if gzip.decompress(args.check.read_bytes()) != raw:
            raise SystemExit("derived data mismatch")
    else:
        with args.output.open("xb") as stream:
            stream.write(gzip.compress(raw, mtime=0))
