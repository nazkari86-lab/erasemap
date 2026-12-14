"""Class-only auditing must distinguish behavior from claims of erasure."""

import gzip
from itertools import combinations, product
from math import comb

import pytest

from erasemap import live_label_audit as api
from erasemap.label_design import assess, choose
from erasemap.label_pairs import Brackets
from erasemap.label_policy import matches
from erasemap.label_shadow import live_trial
from erasemap.live_external_audit import ModelTarget
from erasemap.live_stores import StoreError
from experiments.run_continuation import BASE, read_json
from experiments.run_label_transfer import run, score, uniform_count
from experiments.run_labels import ORACLE, read_gzip, verify_one


def test_short_bank_and_exact_uniform():
    for n in [1, 4, 7]:
        legal = [[(i + j * i * i) % 3 for i in range(n)] for j in range(4)]
        for b in range(1, n + 1):
            for old in product(range(2), repeat=n):
                hits = sum(
                    all(any(row[j] != old[j] for j in ids) for row in legal)
                    for ids in combinations(range(n), b)
                )
                assert uniform_count(legal, list(old), b) == (hits, comb(n, b))
    raw = read_gzip(BASE / "results/labels-transfer-torch-v1.json.gz")
    single = [r for r in raw["cases"] if len(r["clean"][0]) < 16]
    assert len(single) == 1
    row = single[0]
    assert score(row)["points"] == 15
    row["orders"]["round_robin"][-1] = row["orders"]["round_robin"][0]
    with pytest.raises(ValueError):
        score(row)


def test_joint_responses_and_one_error():
    allowed = [[0] * 6, [1] * 6]
    assert matches([1, 0, 1, 0, 1, 0], allowed)["ties"] == 2
    for x in product(range(2), repeat=6):
        d = matches(x, allowed)["minimum"]
        near = min(
            matches([int(j == k) ^ a for j, a in enumerate(x)], allowed)["minimum"]
            for k in range(7)
        )
        assert (near > 1) == (d > 2)
    with pytest.raises(ValueError):
        assess(allowed, allowed, [0, 0])
    with pytest.raises(ValueError):
        matches([1, 2], [])


def test_greedy():
    cuts = [0b101110, 0b110011, 0b011100, 0b011111, 0b111000, 0b001001]
    for cap, b in product([1, 3], range(1, len(cuts) + 1)):

        def value(group, cap=cap):
            return sum(min(cap, sum((cuts[j] >> k) & 1 for j in group)) for k in range(6))

        ids, v = choose(cuts, b, cap)
        optimum = max(map(value, combinations(range(len(cuts)), b)))
        assert len(set(ids)) == b and v == value(ids)
        assert v * b**b >= optimum * (b**b - (b - 1) ** b)


def test_label_reference_and_policy():
    actual = live_trial("emg", 17, 17)
    row = actual["base"]
    oracle = next(
        r
        for r in read_gzip(ORACLE)["cases"]
        if r["dataset"] == "emg" and r["seed"] == 17 and r["owner"] == 17
    )
    verify_one(row, oracle)
    assert len(actual["policy"]["arms"]) == 25
    assert len(actual["design"]["orders"]["shadow"]) == 16
    oracle["labels"]["12"]["stale"][0] = True
    with pytest.raises(ValueError):
        verify_one(row, oracle)
    row["replay_checks"] -= 1
    with pytest.raises(ValueError, match="Control"):
        verify_one(row, oracle)
    assert (
        read_json(BASE / "results/labels-transfer-v1.json")["summary"]["all"]["new"]["arms"] == 3680
    )


def test_third_class():
    interval = Brackets(((0.0,), (1.0,)), ("zero", "one"), (0,))
    seg = interval.refine(lambda _: ["middle"])
    assert seg.labels == ("zero", "middle")
    with pytest.raises(ValueError):
        seg.refine(lambda _: [1])
    with pytest.raises(ValueError):
        seg.refine(lambda _: [True])


@pytest.mark.parametrize(
    "raw", ["1", "0,,2\n1,3,4", "NaN\n2", "0\n0", "1,0\n2", "1e80\n1", "1_2\n9"]
)
def test_bad_inputs(raw):
    with pytest.raises(ValueError):
        api.parse_pairs(raw)


def test_fail_closed(monkeypatch):
    targets = {k: ModelTarget(k, "") for k in ("live", "restored")}
    params = dict(pairs="0\n1", depth="4", revision="test")

    def check(case):
        called = []

        def service(endpoint, key, token, d, **kwargs):
            called.append(endpoint)
            classes = [int(x[0] >= 0.5) for x in d["inputs"]]
            version = endpoint
            if case == "drift" and len(called) > 1:
                version = "unexpected"
            if endpoint == "restored":
                if case == "float":
                    classes = [0.2] * len(classes)
                if case == "unstable" and called.count(endpoint) > 1:
                    classes[0] = 1 - classes[0]
                if case == "type":
                    classes = list(map(str, classes))
                if case == "equal":
                    version = "live"
            return dict(model_version=version, predictions=classes)

        monkeypatch.setattr(api, "_service_json", service)
        return api.compare_labels(targets, "old" if case == "checkpoint" else "", params, "test")

    assert check("ok")["status"] == "NO_DIFFERENCE_OBSERVED"
    for key in ("drift", "unstable", "equal", "type", "float", "checkpoint"):
        with pytest.raises(StoreError):
            check(key)
    with pytest.raises(StoreError):
        api.compare_labels(targets, "", params, "changed")


def test_transfer_rejects_replaced_reference(tmp_path):
    fake = tmp_path / "copy.json.gz"
    fake.write_bytes(gzip.compress(b"{}"))
    with pytest.raises(ValueError, match="reference differs"):
        run(fake)
