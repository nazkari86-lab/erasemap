"""Regression tests for the file boundary and the paired recovery study."""

from dataclasses import replace
from hashlib import sha256
from pathlib import Path

import pytest

from erasemap.release_journal import POLICY, batches
from erasemap.resilient_replay import PARITY, Resilient
from erasemap.restricted_replay import (
    Reads,
    Store,
    block_file,
    matching,
    payload_file,
    restore,
)
from erasemap.restricted_study import Published, audit, timed_case
from erasemap.stream_archive import Unverified
from erasemap.stream_data import Data
from experiments.run_continuation import read_json
from experiments.run_restricted import REPORT, check_costs, portable
from experiments.time_restricted import CLOCK, check, summarize
from scripts.verify_replay_access import calculate


@pytest.fixture
def small():
    ids = tuple(range(1, 21))
    parts = {(p, s): ((p % 6, (p * 0.012 + s * 0.1,) * 18),) for p in ids for s in (1, 2)}
    return Data("small", "fixture", ids, parts, parts[1, 1])


@pytest.fixture
def release(tmp_path, small):
    pub = Published.prepare(tmp_path, small, 17)
    old = pub.pin
    pub.advance(1)
    pub.advance(8)
    safe = pub.export(tmp_path / "allowed", small)
    return pub, old, safe


def test_no_payload_opened_by_metadata(tmp_path, small):
    store = Store.export(tmp_path / "disk", small, tuple(small.parts))
    trace = Reads()
    data = store.reader(trace)
    model = Resilient(data, 17, POLICY)
    assert len(model.costs) == 40
    assert data.routes(batches(data, ())) == small.routes(batches(small, ()))
    assert trace == Reads()
    with pytest.raises(Unverified):
        data.parts[99, 2]


def test_real_file_opens_are_permitted_even_in_complete_store(release, monkeypatch):
    pub, _, safe = release
    history = pub.journal.read(pub.pin)
    allowed = matching(history, 0, pub.archives[0])
    assert PARITY not in allowed and len(allowed) < len(pub.archives[0].files) - 1
    assert not block_file(safe.root, (1, 1)).exists()
    assert not payload_file(safe.root, 0, PARITY).exists()
    logs = []
    real = Path.open

    def track(path, *args, **kwargs):
        if path.suffix == ".bin":
            logs.append(path)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", track)
    restored = restore(pub.store, pub.journal.path, 17, pub.pin, 0)
    assert logs == [
        *(payload_file(pub.store.root, 0, k) for k in restored.reads.files),
        *(block_file(pub.store.root, k) for k in restored.reads.blocks),
    ]
    assert set(restored.reads.files) <= allowed.keys()
    assert all(owner not in (1, 8) for owner, _ in restored.reads.blocks)
    assert restore(safe, pub.journal.path, 17, pub.pin, 0) == restored
    assert pub.sequential(0).state == restored.state


@pytest.mark.parametrize("damage", ["lost", "wrong", "oversized"])
def test_optional_checkpoint_failure_does_not_reopen_revoked_files(release, damage):
    pub, _, safe = release
    args = (safe, pub.journal.path, 17, pub.pin, 0)
    correct = restore(*args)
    key = correct.reads.files[0]
    path = payload_file(safe.root, 0, key)
    if damage == "lost":
        path.unlink()
    else:
        path.write_bytes(bytes(path.stat().st_size + int(damage == "oversized")))
    new = restore(*args)
    assert new.state == correct.state and new.work > correct.work
    assert new.reads.skipped == [key]


@pytest.mark.parametrize("failure", ["lost", "changed", "truncated", "oversized", "signature"])
def test_required_input_failure_stops_release(release, failure):
    pub, _, safe = release
    args = (safe, pub.journal.path, 17, pub.pin, 0)
    path = block_file(safe.root, restore(*args).reads.blocks[0])
    raw = path.read_bytes()
    if failure == "lost":
        path.unlink()
    elif failure == "signature":
        (safe.root / "signature-0").write_bytes(bytes(64))
    else:
        path.write_bytes({"changed": bytes(len(raw)), "truncated": raw[:-1],
                          "oversized": raw + b"x"}[failure])
    with pytest.raises(Unverified):
        restore(*args)


def test_rollback_rejected_before_access(release, monkeypatch):
    pub, old, safe = release
    monkeypatch.setattr(Store, "header", lambda *_: pytest.fail("Opened stale archive"))
    for pin, turn in [(old, 0), (pub.pin, True), (pub.pin, 2), (pub.pin, -1)]:
        with pytest.raises(Unverified):
            restore(safe, pub.journal.path, 17, pin, turn)
    with pytest.raises(ValueError):
        restore(safe, pub.journal.path, 17, pub.pin, 0, method="other")


def test_validated_final_state_even_with_changed_trusted_table(release):
    pub, _, safe = release
    args = (pub.journal.path, 17, pub.pin, 0)
    key = restore(safe, *args).reads.blocks[0]
    fake = bytes(block_file(safe.root, key).stat().st_size)
    block_file(safe.root, key).write_bytes(fake)
    rows = dict(safe.rows)
    rows[key] = replace(rows[key], digest=sha256(fake).hexdigest())
    with pytest.raises(Unverified):
        restore(replace(safe, rows=rows), *args)


def test_dashboard_measurement_for_intermediate_target(small, monkeypatch):
    monkeypatch.setattr("erasemap.restricted_study.load_data", lambda *_: small)
    result = timed_case("small", 17, 0, 1, 3)
    assert result["access"] == audit("small", 17, 0)["pairs"][4]
    assert len(result["samples"]) == 4
    assert {r["fingerprint"] for r in result["warmup"]} == {result["access"]["fingerprint"]}
    for j, t in ((3, 3), (True, 3), (1, False), (4, 6), (-1, 1)):
        with pytest.raises(ValueError):
            timed_case("small", 17, 0, j, t)


def test_all_observations_match_separate_count():
    result = read_json(REPORT)
    reference = calculate()
    check_costs(result, reference)
    reference[0]["direct_forbidden"] = 1
    with pytest.raises(ValueError):
        check_costs(result, reference)
    assert len(summarize(read_json(CLOCK))["lag"]) == 5


@pytest.mark.parametrize("field", ["ns", "cpu_ns", "fingerprint", "steps", "method", "files",
                                   "forbidden_rows", "block_bytes", "state_bytes", "order", "size"])
def test_invalid_data_rejected(field):
    data = read_json(CLOCK)
    group = data["cases"][0]["samples"][1]
    if field == "order":
        group.reverse()
    elif field == "size":
        group.pop()
    else:
        group[0][field] = False
    with pytest.raises(ValueError):
        check(data)


def test_cross_runtime_check_keeps_every_local_target_exact():
    data = read_json(REPORT)
    original = portable(data)
    for pair in data["cases"][0]["pairs"]:
        if pair["target"] == 2:
            pair["fingerprint"] = "e" * 64
    assert portable(data) == original
    data["cases"][0]["pairs"][2]["fingerprint"] = "a" * 64
    with pytest.raises(ValueError):
        portable(data)
    with pytest.raises(ValueError):
        portable({**data, "max_gap": 0.001})
