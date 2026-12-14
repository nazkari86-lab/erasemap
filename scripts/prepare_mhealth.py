"""Acceleration-only non-overlapping 2s windows from UCI MHEALTH 319."""

import argparse
import gzip
import math
from hashlib import sha256
from pathlib import Path
from statistics import fmean
from zipfile import ZipFile

SOURCE = "16ad0ce709f3f00df18f348610d15bce0884b79e2143f57f446493673f02b8e0"
COLS = (0, 1, 2, 5, 6, 7, 14, 15, 16)


def features(window):
    for col in zip(*window, strict=True):
        mean = fmean(col)
        sd = math.sqrt(fmean((v - mean) ** 2 for v in col))
        diff = fmean(abs(col[j + 1] - col[j]) for j in range(99))
        for value in (mean, sd, diff):
            yield round(10000 * math.tanh(value / 10))


def windows(source):
    with source.open("rb") as file:
        if sha256(file.read()).hexdigest() != SOURCE:
            raise ValueError("Wrong MHEALTH archive")
    with ZipFile(source) as z:
        for owner in range(1, 11):
            label = 0
            window = []
            with z.open(f"MHEALTHDATASET/mHealth_subject{owner}.log") as data:
                for line in data:
                    fields = line.split()
                    if len(fields) != 24 or not 0 <= int(fields[-1]) <= 12:
                        raise ValueError("Wrong sample format")
                    if int(fields[-1]) != label:
                        window = []
                        label = int(fields[-1])
                    if label:
                        window.append(tuple(float(fields[j]) for j in COLS))
                        if len(window) == 100:
                            yield (owner, label, *features(window))
                            window = []


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    rows = list(windows(args.archive))
    a, b = ({r[2:] for r in rows if (r[0] <= 8) == v} for v in (True, False))
    if a & b:
        raise ValueError("Cross-group duplicate feature vectors")
    raw = "".join(",".join(map(str, r)) + "\n" for r in rows).encode()
    with args.output.open("xb") as file:
        file.write(gzip.compress(raw, mtime=0))
    print(sha256(raw).hexdigest(), len(rows), [sum(r[0] == i for r in rows) for i in range(1, 11)])


if __name__ == "__main__":
    main()
