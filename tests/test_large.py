"""Check the public reports, separately from the costly runs producing them."""

import hashlib
import json
from pathlib import Path

import pytest

from scripts import check_large

ROOT = Path(__file__).resolve().parents[1]


def sha(path):
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def load(name):
    return json.loads((ROOT / "benchmark/results" / (name + ".json")).read_text())


def test_full_parameters_and_continuation():
    for platform, seed in [("linux", i) for i in (13, 37, 71)] + [("mac", 13)]:
        r = load(f"bert-base-{platform}{seed}")
        assert r["code"] == sha("experiments/run_bert_base.py")
        check_large.check_protocol(r)
        s = r["study"]
        assert s["seed"] == seed
        assert s["trainable"] >= s["changed_scalars"] > 100_000_000
        assert s["changed_tensors"] == s["optimizer_tensors"] == 201
        rows = s["trials"]
        assert len(rows) == 5
        assert sum(t["repair"]["steps"] for t in rows) == 56
        for t in rows:
            assert t["exact"] and t["full"]["steps"] == 16
            assert len(set(t["removed_indices"])) == 4
            for when in ("now", "next"):
                assert t["repair"][when] == t["full"][when]
                for field in ("weights", "optimizer", "logits"):
                    assert len(bytes.fromhex(t["full"][when][field])) == 32
            assert t["stale_now"]["max_gap"] == 0 < t["stale_next"]["max_gap"]


def test_split_pairs_and_index_restoration():
    r = load("large-ridge")
    assert r["code"] == sha("experiments/run_large_ridge.py")
    assert r["info"]["code"] == sha("experiments/large_features.py")
    check_large.check_protocol(r)
    b = r["bank"]["trials"]
    assert len(b) == 12 and all(t["exact_future"] for t in b)
    assert {(t["seed"], t["removed"]) for t in b} == {
        (i, n) for i in (13, 37, 71) for n in (1, 10, 100, 1000)
    }
    tofu = r["tofu"]["trials"]
    assert [t["removed"] for t in tofu] == [40, 200, 400]
    assert all(t["exact_stats"] and t["exact_weights"] for t in b + tofu)
    q = load("tofu-recovery")
    assert q["code"] == sha("experiments/tofu_recovery.py")
    for t, x in zip(tofu, q["trials"], strict=True):
        assert x["split"] == t["split"]
        assert x["clean_weights"] == t["solution"]
        n = t["removed"]
        assert x["remaining"] == 4000 - n
        assert x["inventory"] == [n, 0, n, 0]
        m = t["removed_hits"]
        assert x["top1_exact_id"] == [m["before"], m["after"], 0, m["after"], 0]


def test_offline_comparison(monkeypatch, capsys):
    import pytest

    from scripts import check_large

    check_large.main()
    output = capsys.readouterr().out
    assert "168 из 240" in output
    assert output.count("313 → 254 → 0 → 254 → 0") == 2
    bad = load("bert-base-linux13")
    bad["study"]["trials"][0]["repair"]["next"]["optimizer"] = "00" * 32
    monkeypatch.setattr(check_large, "read", lambda name: bad)
    with pytest.raises(ValueError, match="State mismatch"):
        check_large.check_bert("linux", 13)


def test_archived_protocol_change_is_detected(monkeypatch, tmp_path):
    observed = load("large-ridge")
    with pytest.raises(ValueError, match="historical protocol"):
        check_large.check_protocol({**observed, "protocol": check_large.DISTRIBUTED_PROTOCOL})
    (tmp_path / "benchmark").mkdir()
    (tmp_path / "benchmark/large10.txt").write_text("unexpected replacement")
    monkeypatch.setattr(check_large, "ROOT", tmp_path)
    with pytest.raises(ValueError, match="Protocol changed"):
        check_large.check_protocol(observed)
