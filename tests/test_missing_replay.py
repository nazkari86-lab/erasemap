"""Coverage, disclosure, isolation and refusal checks for the lost-input study."""

from pathlib import Path

import pytest

from erasemap.missing_replay import Catalog, execute, export, payload_names, state_bytes
from erasemap.missing_study import Study, census, panel_trial
from erasemap.neural_state import Network
from erasemap.restricted_replay import Reads
from erasemap.restricted_study import Published
from erasemap.stream_archive import Unverified
from erasemap.stream_data import Data
from experiments.run_continuation import BASE, read_json
from experiments.run_missing import PROTOCOL, REPORT, check_counts
from scripts.verify_isolation import ERRORS, IMAGE, validate_config
from scripts.verify_missing_blocks import verify
from scripts.verify_recovery_receipt import digest


@pytest.fixture
def example(tmp_path):
    ids = (1, 3, 5, 6, 7, 8, 11, 14, 15, 16, 17, 19, 21, 22, 23, 25, 26, 27, 28, 29)
    parts = {(p, s): ((p % 6, (p * 0.012 + s * 0.1,) * 18),) for p in ids for s in (1, 2)}
    data = Data("tiny", "fixture", ids, parts, parts[1, 1])
    pub = Published.prepare(tmp_path, data, 17)
    for owner in data.events(1):
        pub.advance(owner)
    return Study.current(data, pub, 5)


def test_loss_sets_and_disclosure(example, tmp_path):
    c = example.catalog
    groups, yes, no = census(c)
    assert [g["cases"] for g in groups] == [1, 30, 435]
    assert c.choose((), 0).needed == c.blocks
    assert c.choose(yes, 0) is None
    assert c.choose(no, 5) is None
    assert c.choose(yes, 2).work >= c.choose(yes, 5).work
    root = tmp_path / "reader"
    token = export(c, example.publisher.journal.path, root, yes, 2)
    expected = c.choose(yes, 2)
    assert {f.name for f in root.glob("*.bin")} == payload_names(root, expected)
    outcome = execute(root, token)
    assert outcome.plan == expected
    assert not set(yes).intersection(outcome.meter.blocks)
    assert state_bytes(outcome.state) == state_bytes(example.truth)
    assert all(p[0] not in c.history.current.deleted for p in outcome.meter.blocks)
    assert not list(root.glob("state-*--1-0.bin"))


def test_unavailable_means_zero_input_access(example, tmp_path, monkeypatch):
    c = example.catalog
    _, _, no = census(c)
    folder = tmp_path / "reject"
    token = export(c, example.publisher.journal.path, folder, no, 5)
    assert not list(folder.glob("*.bin"))
    monkeypatch.setattr(Network, "learn", lambda *_: pytest.fail("training on refusal"))
    outcome = execute(folder, token)
    assert outcome.state is None and outcome.plan is None and outcome.meter == Reads()


@pytest.mark.parametrize("failure", ["extra", "signature", "block", "lost", "substitute",
                                     "wrong_epoch", "request", "pin", "link", "journal"])
def test_recovery_never_releases_on_unverified_input(example, tmp_path, failure):
    root = tmp_path / "reader"
    token = export(example.catalog, example.publisher.journal.path, root, (), 2)
    file = next(root.glob("block-*.bin"))
    if failure == "extra":
        (root / "unexpected").touch()
    if failure == "signature":
        (root / "signature-0").write_bytes(bytes(64))
    if failure == "block":
        file.write_bytes(bytes(file.stat().st_size))
    if failure == "lost":
        file.unlink()
    if failure == "substitute":
        state = next(root.glob("state-*.bin"))
        state.write_bytes(bytes(state.stat().st_size))
    if failure == "wrong_epoch":
        (root / "manifest-1").write_bytes((root / "manifest-0").read_bytes())
    if failure == "request":
        (root / "request.json").write_bytes(b"{}")
    if failure == "pin":
        token = "0" * 64
    if failure == "link":
        (root / "extra").symlink_to(file)
    if failure == "journal":
        (root / "journal.db").write_bytes(b"broken")
    with pytest.raises(Unverified):
        execute(root, token)


def test_reject_duplicate_loss_invalid_source_and_changed_roster(example):
    c = example.catalog
    for lost, cap in [(((True, 1),), 2), (((999, 1),), 1), (c.blocks[:1] * 2, 1),
                      ((), 6), ((), -1), ((), True)]:
        with pytest.raises(ValueError):
            c.choose(lost, cap)
    with pytest.raises(Unverified):
        Catalog(c.history, example.publisher.store)


def test_real_har_pair_and_failure():
    result = panel_trial("har", 1, "7-1", "8-1")
    one, two, all_versions = result["trials"]
    assert one["status"] == "refused" and not one["blocks"]
    assert two["versions"] == [1, 4] and two["steps"] == 90
    assert two["blocks"] == all_versions["blocks"]
    assert result["group"]["pair"] - result["group"]["single"] == 18
    for a, b in [("3-1", ""), ("7-1", "7-1"), ("example", "7-2"), ("1-2", "x")]:
        with pytest.raises(ValueError):
            panel_trial("har", 1, a, b)


def test_oracle_and_observed_results():
    report = read_json(REPORT)
    oracle = verify()
    check_counts(report, oracle)
    oracle[0]["groups"][0]["digest"] = "a" * 64
    with pytest.raises(ValueError):
        check_counts(report, oracle)
    assert len({tuple(r["digest"] for r in c["groups"]) for c in report["cases"]}) > 1
    assert all(c["tests"][0]["status"] == "exact" and c["tests"][1]["status"] == "refused"
               for c in report["cases"])
    isolated = read_json(BASE / "results/isolated-arm64-v1.json")
    assert isolated["protocol"] == report["protocol"] == digest(PROTOCOL)
    assert isolated["image"] == IMAGE
    expected = [c for c in report["cases"] if (c["target"], c["seed"]) == (5, 17)]
    for live, ref in zip(isolated["cases"], expected, strict=True):
        for key in ("target", "seed", "start", "dataset"):
            assert live[key] == ref[key]
        for row, verdict in zip(ref["tests"], ["allowed", "denied"], strict=True):
            assert row == {k: v for k, v in live[verdict].items() if k in row}
        assert len(live["allowed"]["state_sha256"]) == 64
        assert live["denied"]["state_sha256"] is None
    witness = isolated["cases"][9]
    assert witness["single"]["status"] == "refused"
    assert witness["controls"] == {k: dict(status="rejected", reason=v)
                                    for k, v in ERRORS.items()}


@pytest.mark.parametrize("change", ["extra", "rw", "network", "privilege", "wrong_root", "uid"])
def test_inspection_fails_closed(change):
    mounts = {"/input": Path("/tmp/input"), "/runtime": Path("/tmp/lib")}
    config = dict(NetworkMode="none", ReadonlyRootfs=True, Privileged=False, CapAdd=[],
                  CapDrop=["ALL"], SecurityOpt=["no-new-privileges"])
    info = dict(HostConfig=config, Config=dict(User="65534:65534"), Mounts=[
        dict(Type="bind", Source=str(v), Destination=k, RW=False) for k, v in mounts.items()
    ])
    validate_config(info, mounts)
    if change == "extra":
        info["Mounts"].append(info["Mounts"][0])
    if change == "rw":
        info["Mounts"][0]["RW"] = True
    if change == "network":
        config["NetworkMode"] = "bridge"
    if change == "privilege":
        config["Privileged"] = True
    if change == "wrong_root":
        info["Mounts"][0]["Source"] = "/tmp"
    if change == "uid":
        info["Config"]["User"] = "0"
    with pytest.raises(RuntimeError):
        validate_config(info, mounts)
