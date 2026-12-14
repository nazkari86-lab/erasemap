"""Rebuild the small, fixed-feature UCI HAR fixture without extracting the archive."""
from __future__ import annotations

import argparse
import gzip
from decimal import ROUND_HALF_EVEN, Decimal
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

ARCHIVE = "c00b803081a5c797cd5e4b83700a9810b38d53d9d84e01917e090e1fdbc81031"
COLUMNS = [start + j for start in (0, 40, 120) for j in range(6)]


def convert(source: Path) -> bytes:
    data = source.read_bytes()
    if sha256(data).hexdigest() != ARCHIVE:
        raise ValueError("Unexpected UCI HAR archive")
    with ZipFile(BytesIO(data)) as archive:
        nested = archive.read("UCI HAR Dataset.zip")
    result = bytearray()
    with ZipFile(BytesIO(nested)) as inner:
        for split, expected in (("train", 7352), ("test", 2947)):
            base = f"UCI HAR Dataset/{split}/"
            subjects, labels = (
                inner.read(f"{base}{key}_{split}.txt").split() for key in ("subject", "y")
            )
            if len(subjects) != expected:
                raise ValueError("Unexpected split")
            with inner.open(f"{base}X_{split}.txt") as lines:
                for owner, label, line in zip(subjects, labels, lines, strict=True):
                    tokens = line.split()
                    if len(tokens) != 561:
                        raise ValueError("Wrong feature width")
                    features = [
                        int((Decimal(tokens[j].decode()) * 10000).quantize(1, ROUND_HALF_EVEN))
                        for j in COLUMNS
                    ]
                    row = [split, str(int(owner)), str(int(label)), *map(str, features)]
                    result.extend((",".join(row) + "\n").encode())
    return bytes(result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    payload = convert(args.source)
    args.output.write_bytes(gzip.compress(payload, mtime=0))
    print("Uncompressed SHA-256:", sha256(payload).hexdigest())
