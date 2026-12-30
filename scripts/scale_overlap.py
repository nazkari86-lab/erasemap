"""Stress-test text overlap using a stricter secondary exclusion rule."""

import csv
import io
import json
import re
from pathlib import Path

from scripts.check_holdout import D, expected, samples, sha, verify


def read(name):
    raw = (Path.home() / ".cache/erasemap/polyai" / name).read_bytes()
    pin = json.loads((D.parent / "bank77/source.json").read_bytes())["original"][name]
    if sha(raw) != pin:
        raise ValueError("CSV source")
    return [
        re.sub(r"\W+", "", r["text"].casefold()) for r in csv.DictReader(io.StringIO(raw.decode()))
    ]


def run():
    train = read("train.csv")
    test = read("test.csv")
    earlier = samples(False)
    used = {train[i] if not part else test[i] for part, i, _ in earlier}
    ids, labels = expected("smol")
    unique = {test[i] for i in ids}
    if unique & used or len(unique) != len(ids):
        raise ValueError("overlap with earlier experiment")
    broad = set(train)
    omit = [i for i in ids if test[i] in broad]
    kept = [j for j, i in enumerate(ids) if i not in omit]
    out = dict(omitted=omit, n=len(kept))

    def score(record):
        return sum(record["pred"][i] == labels[i] for i in kept)

    for key in ["smol", "pythia"]:
        data = json.loads((D / (key + "-holdout.json")).read_bytes())
        if len(list(verify(data, key))) != 9:
            raise ValueError("incomplete")
        out[key] = dict(
            center=score(data["base"]),
            adapter=[score(r["cases"]["single"]["before"]) for r in data["runs"]],
        )
    return out


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
