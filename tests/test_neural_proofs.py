import hashlib
import json
from pathlib import Path
from statistics import median

import pytest

from erasemap.adam_probe import Probe
from erasemap.transition import new_query

BASE = Path(__file__).resolve().parents[1]


def sha(path):
    return hashlib.sha256((BASE / path).read_bytes()).hexdigest()


def read(name):
    return json.loads((BASE / f"benchmark/results/{name}.json").read_text())


def test_query_at_each_boundary():
    d = new_query(161, "208 802 -1023 -1023 1023 379 229 -1023")
    assert (d["changes"], d["raw_errors"], d["errors"]) == (193, 3, 0)
    assert d["target"] == [927, 1214, 2107, 2102, 446]
    assert all(s["served"] == d["target"] for s in d["stages"])
    assert new_query(1, "0,0,0,0,0,0,0,0")["target"] == list(range(5))
    for bad in ("1", "0 0 0 0 0 0 0 1.1", "0 0 0 0 0 0 0 100000", ""):
        with pytest.raises(ValueError):
            new_query(161, bad)


def test_distinguish_moments():
    for t in (2, 4, 128, 1024):
        p = Probe(t, rate=0.002)
        for m in (-0.02, 0, 0.045):
            y = p.simulate(0.25, m, 0.005)
            assert p.decode(0.25, *y) == pytest.approx((m, 0.005), abs=1e-9)
        # A single positive step can be blind when its numerator is zero.
        p = Probe(t, 0.5, amplitude=0.25, beta1=0.5)
        left = p.simulate(0.0, -0.25, 0.1)
        right = p.simulate(0.0, -0.25, 0.3)
        assert left[0] == right[0] and left[1] != right[1]
        for x in (1.0, float("nan"), float("inf")):
            with pytest.raises(ValueError):
                p.decode(x, x, x)


def test_protocol_and_totals():
    check = read("paired_adam")
    assert check["protocol"] == sha("benchmark/paired_adam.txt")
    assert check["code"] == sha("experiments/run_paired_adam.py")
    normal = check["controls"]["ordinary"]
    assert normal[0][0] == normal[0][1] and all(a != b for a, b in normal[1:])
    assert all(a == b for a, b in check["controls"]["rounded"])
    for kind in ("tiny", "mini"):
        d = read("transformer-" + kind)
        assert check["trainer"] == d["info"]["code"] == sha("experiments/run_transformers.py")
        assert check["pins"] == d["info"]["pins"] == sha("benchmark/text_inputs.json")
        assert d["info"]["protocol"] == sha("benchmark/transformers.txt")
        rows = [r for run in d["study"]["runs"] for r in run["trials"]]
        summary = d["summary"]
        keys = [(s, i) for s in (13, 37, 71) for i in range(5)]
        for sample in (rows, check["rows"][kind]):
            assert [(r["seed"], r["request"]) for r in sample] == keys
        for r in check["rows"][kind]:
            changes = r["changed_parameters"]
            assert changes["repair"] == [0, 0]
            assert all(min(changes[k]) > 0 for k in ("first", "second", "both"))
        for r in rows:
            for phase in ("now", "next"):
                assert r[phase]["exact_state"]
                assert r[phase]["repair"] == {"top1": 0, "gap": 0.0}
            assert r["now"]["stale"]["gap"] == 0 and r["next"]["stale"]["gap"] > 0
        for arm in ("repair", "full"):
            assert summary[arm + "_ms"] == median(r[arm + "_ms"] for r in rows)
            assert summary[arm + "_steps"] == sum(r[arm + "_steps"] for r in rows)
        assert summary["trials"] == summary["exact_both"] == len(rows)
        assert summary["stale_changes"] == sum(r["next"]["stale"]["top1"] > 0 for r in rows)


def test_remote_repeats_the_same_requests_against_its_own_oracle():
    for kind in ("tiny", "mini"):
        d = read("transformer-" + kind)
        linux = read("transformer-" + kind + "-linux")
        assert linux["info"]["machine"] == "x86_64"
        for key in ("pins", "protocol", "code"):
            assert linux["info"][key] == d["info"][key]
        for key in ("train", "test", "future", "classes", "trainable"):
            assert linux["study"][key] == d["study"][key]
        for key in ("exact_both", "trials", "repair_steps", "full_steps"):
            assert linux["summary"][key] == d["summary"][key]
        for a, b in zip(d["study"]["runs"], linux["study"]["runs"], strict=True):
            for x, y in zip(a["trials"], b["trials"], strict=True):
                for key in ("seed", "request", "removed", "repair_steps", "full_steps"):
                    assert y[key] == x[key]
                for phase in ("now", "next"):
                    assert y[phase]["exact_state"]
                    assert y[phase]["repair"] == {"top1": 0, "gap": 0.0}
                assert y["now"]["stale"]["gap"] == 0
                assert y["next"]["stale"]["gap"] > 0
