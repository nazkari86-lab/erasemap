"""Recreate four frames and the complete classification-change breakdown from the Linux run."""

import argparse
import gzip
import hashlib
import json
import struct
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
D = ROOT / "benchmark/vision16"


def counts():
    d = json.loads((D / "linux.json").read_bytes())
    r = next(x for x in d["runs"] if x["seed"] == 37)
    c = r["cases"]["single"]
    labels = d["labels"]
    old, new = [
        d["answers"][a["now"]["logits"]]["pred"] for a in (r["baseline"], c["arms"]["refit"])
    ]
    groups = {"corrected": [], "lost": [], "other": []}
    for i in range(60000, 70000):
        if old[i] != new[i]:
            group = (
                "corrected" if new[i] == labels[i] else "lost" if old[i] == labels[i] else "other"
            )
            groups[group].append(i)
    indexes = [*c["excluded"], *(g[0] for g in groups.values())]
    return {k: len(g) for k, g in groups.items()}, [
        ("train" if i < 60000 else "t10k", i if i < 60000 else i - 60000, labels[i], old[i], new[i])
        for i in indexes
    ]


def chunk(tag, data):
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))


def png(data):
    raw = b"".join(
        (b"\0" + b"".join(bytes([v]) * 6 for v in data[i : i + 28])) * 6 for i in range(0, 784, 28)
    )
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">2I5B", 168, 168, 8, 0, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", type=Path)
    args = parser.parse_args()
    changes, examples = counts()
    print(changes)
    for split, idx, y, before, after in examples:
        print(split, idx, y, before, after)
        if args.export:
            name = split + "-images-idx3-ubyte.gz"
            raw = (ROOT / "private" / name).read_bytes()
            if (
                hashlib.sha256(raw).hexdigest()
                != json.loads((D / "pins.json").read_bytes())["files"][name]["sha256"]
            ):
                raise ValueError("input")
            buf = gzip.decompress(raw)
            args.export.mkdir(parents=True, exist_ok=True)
            start = 16 + idx * 784
            (args.export / f"{idx}.png").write_bytes(png(buf[start : start + 784]))
