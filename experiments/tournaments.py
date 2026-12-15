"""Compare against independent integer programs on McKay's tournament catalogues."""

import argparse
import hashlib
import json
from itertools import combinations
from pathlib import Path
from urllib.request import urlopen

import igraph as ig

from erasemap.star import plan_stars

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "benchmark/results/tournaments.json"
SOURCE = "https://users.cecs.anu.edu.au/~bdm/data/"
COUNTS = [1, 2, 4, 12, 56, 456, 6880]
PINS = {
    2: "9a271f2a916b0b6ee6cecb2426f0b3206ef074578be55d9bc94f6f3fe3ab86aa",
    3: "bd80212b5dec58aa23efffad0820023557b925e6203524c183471c6db056a08d",
    4: "94683551f4a9be3f7182dfe60b6d880bfb88889382029e1ca47a43af1576f4af",
    5: "712da2b5b6402f230f8f9e3cdad044f8115073d42e3ccbcf1f3502ee620172cc",
    6: "d9c85e10aaa6a1a71d0358f828ee01a2c5a7a8ad5cb7705ee503231d7d73c8f7",
    7: "0cfe541b63bbb90eecda8d6e1f717aaba021c1a6d8ba6fe7cf6ba7bd58b9fd86",
    8: "26203e97cc710e14aa64a426512618add39b9f42f7a619dcf3058c35df15b37a",
}


def solve(n, line):
    arcs = []
    old, clean = [], []
    if set(line) - set("01"):
        raise ValueError("Expected upper triangle")
    for (u, v), c in zip(combinations(range(n), 2), line, strict=True):
        if c == "0":
            u, v = v, u
        arcs.append((u, v))
        a, b = [-1] * n, [-1] * n
        a[u], a[v], b[u], b[v] = 2, 3, 0, 1
        old.append(a)
        clean.append(b)
    s = plan_stars(old, clean, 1)
    if s["status"] != "OPTIMAL" or sorted(s["groups"]) != [[i] for i in range(n)]:
        raise ValueError("Incomplete schedule")
    order = {item: i for i, (item,) in enumerate(s["groups"])}
    bad = [q for q, (u, v) in enumerate(arcs) if order[u] > order[v]]
    graph = ig.Graph(n, arcs, directed=True)
    exact = graph.feedback_arc_set(method="ip")
    greedy = graph.feedback_arc_set(method="eades")
    if bad != s["divert"] or s["cost"] != len(exact) or len(bad) != len(exact):
        raise ValueError("Solution differs from igraph")
    return [len(bad), len(greedy)]


def run(directory, download):
    results = {}
    for n, count in enumerate(COUNTS, 2):
        p = directory / f"tourn{n}.txt"
        if download and not p.exists():
            directory.mkdir(exist_ok=True, parents=True)
            with urlopen(SOURCE + p.name, timeout=60) as response:
                data = response.read(300000)
            if hashlib.sha256(data).hexdigest() != PINS[n]:
                raise ValueError("Unexpected download")
            with p.open("xb") as f:
                f.write(data)
        raw = p.read_bytes()
        if hashlib.sha256(raw).hexdigest() != PINS[n]:
            raise ValueError("Unknown input")
        rows = raw.decode("ascii").splitlines()
        if len(rows) != count or len(set(rows)) != count:
            raise ValueError("Wrong tournament count")
        costs = [solve(n, row) for row in rows]
        results[str(n)] = dict(
            cases=count,
            optimal=sum(i for i, _ in costs),
            greedy=sum(j for _, j in costs),
            worse=sum(j > i for i, j in costs),
            peak=max(i for i, _ in costs),
            costs=costs,
        )
        print(n, count, results[str(n)]["worse"], flush=True)
    return dict(igraph=ig.__version__, results=results)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("folder", type=Path)
    ap.add_argument("--download", action="store_true")
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    report = run(args.folder, args.download)
    if args.check:
        if report != json.loads(OUTPUT.read_text()):
            raise ValueError("Different result")
    else:
        with OUTPUT.open("x") as f:
            json.dump(report, f, separators=(",", ":"))
            f.write("\n")
