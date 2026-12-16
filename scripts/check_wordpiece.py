"""Rebuild pinned text lengths with the stand-alone WordPiece implementation."""

import argparse
import csv
import json
from pathlib import Path

from scripts.audit_bank77 import REPORTS, ROOT, canonical, require, sha, source


def check(folder, vocab):
    from tokenizers import BertWordPieceTokenizer

    info = json.loads((ROOT / "benchmark/large_inputs.json").read_bytes())
    require(sha(vocab.read_bytes()) == info["bert/vocab.txt"]["sha256"], "Unexpected vocabulary")
    require(source(folder) == json.loads((REPORTS / "source.json").read_bytes()), "Source")
    tok = BertWordPieceTokenizer(str(vocab), lowercase=True)
    ids = []
    for part in ("train", "test"):
        with (folder / f"{part}.csv").open(encoding="utf-8") as f:
            ids.extend(tok.encode(row["text"]).ids for row in csv.DictReader(f))
    lengths = json.loads((REPORTS / "lengths.json").read_bytes())
    require(lengths == list(map(len, ids)), "Lengths")
    train = set(map(tuple, ids[:10003]))
    overlap = [i for i, v in enumerate(ids[10003:]) if tuple(v) in train]
    common = json.loads((REPORTS / "refit-13.json").read_bytes())["common"]
    require(common["tokens"] == canonical(ids) and common["overlap_ids"] == overlap, "Tokens")
    removed = set()
    for seed in (13, 37, 71):
        record = json.loads((REPORTS / f"repair-{seed}.json").read_bytes())
        excluded = set(record["common"]["excluded"])
        retained = {tuple(ids[i]) for i in range(10003) if i not in excluded}
        require(not any(tuple(ids[i]) in retained for i in excluded), "Identical retained sequence")
        removed.update(excluded)
    require(len(removed) == 231, "Repeated exclusion")
    print("WordPiece", len(ids), "texts,", len(overlap), "test matches")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("csv", type=Path)
    p.add_argument("vocab", type=Path)
    options = p.parse_args()
    check(options.csv, options.vocab)
