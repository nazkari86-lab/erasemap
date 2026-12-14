"""Rebuild the EMG fixture from the original UCI 481 ZIP, without extracting files."""

from __future__ import annotations

import argparse
import gzip
import math
from collections import Counter
from hashlib import sha256
from io import BytesIO
from itertools import groupby
from pathlib import Path
from zipfile import ZipFile

ARCHIVE = "e82247b6478e5a1c5ad621c1f2cc1bb878547c51f01f4e6226abb2a4819ce4ee"
WIDTH = 200


def features(window: list[list[bytes]]) -> list[int]:
    if len(window) != WIDTH:
        raise ValueError("Wrong EMG window")
    amplitudes = []
    changes = []
    for channel in range(1, 9):
        values = [round(100_000 * float(row[channel])) for row in window]
        amplitudes.append(sum(map(abs, values)) / WIDTH)
        changes.append(sum(abs(values[i] - values[i - 1]) for i in range(1, WIDTH)) / (WIDTH - 1))
    # Fixed transform, no sample statistics shared between participants.
    values2 = amplitudes + changes + [sum(amplitudes) / 8, sum(changes) / 8]
    return [round(10000 * (math.log1p(x) - 1.5)) for x in values2]


def convert(source: Path) -> bytes:
    raw = source.read_bytes()
    if sha256(raw).hexdigest() != ARCHIVE:
        raise ValueError("Unexpected UCI EMG archive")
    output = bytearray()
    with ZipFile(BytesIO(raw)) as archive:
        for owner in range(1, 37):
            for session in (1, 2):
                prefix = f"EMG_data_for_gestures-master/{owner:02}/{session}_raw_data_"
                name, = [f for f in archive.namelist() if f.startswith(prefix)]
                rows = archive.read(name).splitlines()[1:]
                if (owner, session) == (34, 1):
                    if len(rows.pop().split()) != 9:
                        raise ValueError("Unexpected last line")
                parsed = [row.split() for row in rows]
                if any(len(row) != 10 for row in parsed):
                    raise ValueError("Incomplete EMG recording")
                counts: Counter[int] = Counter()
                for label, group in groupby(parsed, key=lambda row: int(row[9])):
                    if label in (0, 7):
                        continue
                    segment = list(group)
                    start = (len(segment) - WIDTH * 5) // 2
                    if start < 0:
                        raise ValueError("Short gesture")
                    for i in range(start, start + WIDTH * 5, WIDTH):
                        sample = [owner, session, counts[label], label]
                        sample.extend(features(segment[i : i + WIDTH]))
                        output.extend((",".join(map(str, sample)) + "\n").encode())
                    counts[label] += 1
                if counts != {n: 2 for n in range(1, 7)}:
                    raise ValueError("Unexpected gesture layout")
    return bytes(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    content = convert(args.archive)
    with args.output.open("xb") as handle:
        handle.write(gzip.compress(content, mtime=0))
    print(len(content.splitlines()), sha256(content).hexdigest())
