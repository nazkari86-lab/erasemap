"""Derive opaque, ordered item pairs from the two original UCI CC BY 4.0 archives."""

import argparse
import csv
import gzip
import hashlib
import io
import zipfile
from pathlib import Path

SOURCES = {
    "click": "de43f67460aeb49fd879cb7db3d7d654a5f83e8d6ec466820573ef8a6255a7c6",
    "retail": "f5385cbb54bbebf7196389109c6b0621faab0c304e3702548165e71c84aede8b",
}


def items(kind, z):
    if kind == "click":
        with z.open("e-shop clothing 2008.csv") as stream:
            reader = csv.reader(io.TextIOWrapper(stream, encoding="ascii"), delimiter=";")
            next(reader)
            for row in reader:
                yield row[5], row[5], row[7]
        return
    import openpyxl

    file = io.BytesIO(z.read("Online Retail.xlsx"))
    wb = openpyxl.load_workbook(file, read_only=True, data_only=True)
    try:
        for row in wb.active.iter_rows(min_row=2, values_only=True):
            bill, item, _, count, _, price, customer, _ = row
            if customer and item and count > 0 and price > 0 and not str(bill).startswith("C"):
                yield str(customer), str(bill), str(item)
    finally:
        wb.close()


def build(kind, folder):
    raw = (folder / (kind + ".zip")).read_bytes()
    if hashlib.sha256(raw).hexdigest() != SOURCES[kind]:
        raise ValueError("Wrong source archive")
    lines, previous, seen, names = [], {}, {}, {}
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        for owner, group, item in items(kind, z):
            key = owner, group
            if item in seen.setdefault(key, set()) or len(seen[key]) >= 4:
                continue
            seen[key].add(item)
            if key in previous:
                # A stable hash maps to a fixed public vocabulary even if some owners leave.
                def index(code):
                    return int.from_bytes(hashlib.sha256(code.encode()).digest()[:2], "big") % 4096

                a, b = index(previous[key]), index(item)
                if a != b:
                    who = names.setdefault(owner, len(names) + 1)
                    lines.append(f"{who},{a},{b}\n")
            previous[key] = item
            if len(lines) == 2048:
                break
    if len(lines) != 2048:
        raise ValueError("Incomplete dataset")
    return "".join(lines).encode("ascii")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("archives", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    for key in SOURCES:
        data = build(key, args.archives)
        path = args.output / f"basket-{key}.csv.gz"
        with path.open("xb") as out, gzip.GzipFile(
            filename="", fileobj=out, mode="wb", mtime=0
        ) as z:
            z.write(data)
        print(key, hashlib.sha256(data).hexdigest(), flush=True)
