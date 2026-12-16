"""Validate the public split, 76 intermediate cuts and saved reads without loading weights."""

from collections import Counter

from scripts.audit_bank77 import REPORTS, SEEDS, require, sha
from scripts.verify77 import fixed_report, load


def check(platform):
    doc = load("transition-" + platform + ".json")
    pulse = load("transition-pulse.json")
    require(
        platform == doc["platform"] and doc["round"] == pulse["round"] == 6731677, "Wrong round"
    )
    seed = sha(bytes.fromhex(pulse["signature"]))
    require(
        seed
        == pulse["randomness"]
        == "88c92084a1698c40cb1d59573a5885f06f672c7302993f26c907e9258a401535",
        "Unexpected outcome",
    )
    if platform == "linux":
        require(
            sha((REPORTS / "transition-linux.json").read_bytes())
            == load("transition-job.json")["file"],
            "Linux archive",
        )
    labels = load("source.json")["labels"]
    if platform == "linux":
        fixed_report("linux", labels, reference=doc["reference"])
    count = Counter()
    shown = []
    hidden = []
    for i in sorted(range(3080), key=lambda j: sha(f"{seed}/{j}".encode())):
        count[labels[i]] += 1
        (shown if count[labels[i]] <= 20 else hidden).append(i)
    require(
        doc["known"] == sorted(shown, key=labels.__getitem__) and len(hidden) == 1540,
        "Unexpected split",
    )
    totals = Counter()
    for seed, t in zip(SEEDS, doc["trials"], strict=True):
        require(t["seed"] == seed, "Wrong seed")
        require(
            set(t["orders"]) == set(t["counts"]) == {"all", "restricted", "forward", "backward"},
            "Orders",
        )
        for k, seq in t["orders"].items():
            require(sorted(seq) == list(range(77)), "Wrong order")
            for mode, n, bound in zip(
                ("known", "unseen"), t["counts"][k], t["eligible"], strict=True
            ):
                require(type(n) is int and 0 <= n <= bound <= 1540, "Invalid counts")
                totals[f"{k}_{mode}"] += n
        require(
            t["counts"]["all"] == [0, 0] and t["counts"]["restricted"][0] == 0, "Visible change"
        )
        totals["eligible"] += sum(t["eligible"])
        totals["unseen"] += t["eligible"][1]
        expected = {(i, 1 + j % 76) for j, i in enumerate(hidden)}
        raw = served = 0
        for i, cut, physical, clean, target in t["sample"]:
            require((i, cut) in expected, "Invalid sample")
            expected.remove((i, cut))
            for ranking in (physical, clean, target):
                require(
                    len(ranking) == len(set(ranking)) == 5
                    and all(type(k) is int and 0 <= k < 77 for k in ranking),
                    "Wrong ranking",
                )
            raw += int(physical != target)
            served += int(clean != target)
        require(not expected and raw == t["raw"] and served == t["served"] == 0, "Changed totals")
        totals.update(reads=len(hidden), raw=raw, served=served)
    return totals


if __name__ == "__main__":
    for machine in ("mac", "linux"):
        print(machine, check(machine))
