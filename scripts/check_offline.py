"""Installed-package smoke test on a host without research dependencies."""

import json
from importlib.resources import files

from erasemap import __version__
from erasemap.bounded import resolve
from erasemap.training_audit import joint
from erasemap.transition import example


def check():
    assets = files("erasemap").joinpath("live_dashboard_assets")
    for name in ("app.js", "index.html", "app.css"):
        if not assets.joinpath(name).read_bytes():
            raise ValueError(name)
    old = [[11, 0], [0, 2], [1, 0]]
    response = resolve(
        dict(old=old, clean=[[8, 1], [0, 3], [0, 1]], current=old, queries=[[1, 1]], k=1)
    )
    if response["results"] != [{"ids": [0], "scores": [9], "fetched": [0]}]:
        raise ValueError("Selective lookup mismatch")
    case = joint(1, 1, 17, 16, False)
    count = case["rows"]
    ridge = case["comparisons"]
    neural = case["neural"]["results"]
    if (
        count != dict(before=347, after=0, restored=347, protected=0, retained=6622)
        or ridge["old"]["next_changed_labels"] != 50
        or not ridge["subtraction"]["exact_next_state"]
        or neural["stale"]["after"] != 8
        or not neural["replay"]["exact"]
        or example(1)["joint"] != [[446, 3712]]
    ):
        raise ValueError("Offline replay mismatch")
    print(json.dumps(dict(version=__version__, rows=count, check="passed")))


if __name__ == "__main__":
    check()
