import gzip
import json
from itertools import product

import pytest

from erasemap import consensus, consensus_grid
from erasemap.consensus_replay import inspect_case
from erasemap.gap_audit import matched_pairs
from scripts.verify_gap_report import check, read
from scripts.verify_probe_radius import radius

FIELDS = dict(
    seed="2309",
    user="0",
    first="1",
    second="3",
    steps="2",
    source="stale",
    scope="complete",
    change="0",
)


def test_clean_grid_and_real_counterexample():
    r = inspect_case(FIELDS)
    a = r["arms"][0]
    assert a["observed"] == [0, 0, 0, 0] and a["matrix"] == [[0, 4, 0, 4]] * 16
    assert a["robust"] and a["witness"] == [1, 3] and len(a["pairs"]) == 2
    assert read(json.dumps(r).encode()) == "HAND_GRID"
    a["pairs"] = [[0, 1], [0, 3]]
    with pytest.raises(ValueError):
        check(r)
    for step, change in product(("2", "3"), ("0", "1")):
        clean = inspect_case(dict(FIELDS, steps=step, source="clean", change=change))
        assert all(arm["status"] == "INCONCLUSIVE" for arm in clean["arms"])
        assert check(clean) == "HAND_GRID"
    partial = inspect_case(dict(FIELDS, scope="open"))
    assert check(partial) == "HAND_GRID"
    assert all(a["witness"] is a["robust"] is None for a in partial["arms"])
    missed = inspect_case(dict(FIELDS, seed="2333", user="10", first="3", second="1"))
    assert missed["arms"][0]["status"] == "INCONCLUSIVE"
    assert missed["arms"][2]["status"] == "INCONSISTENT"
    assert check(inspect_case(dict(FIELDS, seed="2203"))) == "HAND_FULL"
    for invalid in (
        dict(seed="2203", steps="3"),
        dict(user="4"),
        dict(seed="0"),
        dict(change="2"),
        dict(extra=""),
        dict(scope="other"),
    ):
        with pytest.raises(ValueError):
            inspect_case(dict(FIELDS, **invalid))


def test_route_cannot_retract_prefix():
    row = consensus.records()[5]
    t = row["table"]
    clean = t[:8]
    plan = consensus.plans(clean, t[8:32], row["meta"])["route"]
    assert min(consensus.trace(plan, clean, t[32])[2]) == 2
    assert len(consensus.trace(plan, clean, t[32])[0]) == 2
    assert consensus.guaranteed(plan, clean, t[32])
    assert radius(clean, t[32], plan.ask, 8, 5) == 2


def test_changed_bank_and_duplicate_requests(tmp_path):
    p = tmp_path / "bank.gz"
    p.write_bytes(gzip.compress(b"{}"))
    for module in (consensus_grid, consensus):
        with pytest.raises(ValueError):
            module.records(p)
    r = consensus_grid.records()[0]
    meta = r["meta"]
    with pytest.raises(ValueError):
        consensus_grid.plans(
            r["table"][:16], r["table"][16:64], dict(meta, ids=[0] * len(meta["ids"]))
        )
    with pytest.raises(ValueError):
        consensus_grid.plans(r["table"][:16], r["table"][16:64], dict(meta, common=0))


def test_pairs_never_count_one_reply_twice():
    # Only edges (0,1), (0,2), (1,3). Greedy (0,1) would lose a pair.
    rows = [[0, 1, 1, 0], [0, 1, 2, 2]]
    assert matched_pairs([1] * 4, rows) == [[0, 2], [1, 3]]
    assert matched_pairs([1] * 4, [*rows, [1] * 4]) == []
    assert len(matched_pairs([0] * 6, [[1, 0, 1, 0, 1, 0]])) == 3
    with pytest.raises(ValueError):
        matched_pairs([1] * 17, [[0] * 17])
    data = dict(
        schema="erasemap.live-gap.v2",
        copy="old",
        live="new",
        input_digest="sha256:" + "0" * 64,
        observed=[0, 0],
        matrix=[[0, 1]],
        complete=True,
        tolerance=0,
        distances=[1],
        possible=[],
        witness=[1],
        calls=4,
        pairs=[[0, 1]],
        status="INCONSISTENT",
    )
    assert check(data) == "ARITHMETIC_ONLY INCONSISTENT"
    with pytest.raises(ValueError):
        check(dict(data, pairs=[]))
    del data["pairs"]
    assert check(dict(data, schema="erasemap.live-gap.v1")) == "ARITHMETIC_ONLY INCONSISTENT"
