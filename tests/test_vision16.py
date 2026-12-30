"""Offline contract tests. No ML packages, downloaded data or trained model required."""

import gzip
import json
import struct

import pytest

from experiments import vision16 as train
from scripts import check_vision16 as audit


def test_manifest():
    manifest = train.PINS.read_bytes()
    assert train.sha(manifest) == audit.PINS
    assert set(json.loads(manifest)["files"]) == {
        f"{split}-{kind}-ubyte.gz"
        for split in ("train", "t10k")
        for kind in ("labels-idx1", "images-idx3")
    }


def archive(header, data):
    raw = gzip.compress(header + data)
    pin = dict(bytes=len(raw), sha256=train.sha(raw), payload_sha256=train.sha(data))
    return raw, pin


def test_idx_checks_before_use():
    pixels = bytes(range(28)) * 28
    raw, pin = archive(struct.pack(">IIII", 2051, 1, 28, 28), pixels)
    assert train.unpack(raw, pin, 1, True) == pixels
    with pytest.raises(ValueError, match="archive checksum"):
        train.unpack(bytes(len(raw)), pin, 1, True)
    with pytest.raises(ValueError, match="payload"):
        train.unpack(raw, dict(pin, payload_sha256="0" * 64), 1, True)
    for width, data in ((27, pixels), (28, pixels[:-1]), (28, pixels + b"x")):
        blob, fields = archive(struct.pack(">IIII", 2051, 1, 28, width), data)
        with pytest.raises(ValueError, match="IDX header or length"):
            train.unpack(blob, fields, 1, True)


def test_label_domain_and_split():
    header = struct.pack(">II", 2049, 2)
    labels = bytes([0, 9])
    raw, pin = archive(header, labels)
    assert train.unpack(raw, pin, 2, False) == labels
    with pytest.raises(ValueError, match="header"):
        train.unpack(raw, pin, 3, False)
    with pytest.raises(ValueError, match="payload"):
        train.unpack(*archive(header, bytes([0, 10])), 2, False)


@pytest.mark.parametrize(("seed", "first_id"), [(13, 45976), (37, 34486), (71, 36834)])
def test_schedule(seed, first_id):
    rows, requests, extra = train.plan(seed)
    order, sample = audit.design(seed)
    assert rows == order and extra == rows[0]
    assert requests == {"single": [first_id], "batch": sample}
    assert len(set(sample)) == 128 and set(sample).isdisjoint(extra)
    for ids in requests.values():
        plan = audit.request(order, ids)
        drop = set(ids)
        clean = [[i for i in row if i not in drop] for row in rows]
        assert clean[: train.CUT] == rows[: train.CUT]
        assert train.signature(clean) == plan["schedule"]
        assert sum(map(len, clean[train.CUT :])) == plan["replay_images"]
        assert len(clean[train.CUT :]) == plan["replay_steps"]
    with pytest.raises(ValueError, match="Unsafe deletion"):
        audit.request(order, [extra[0]])


def test_scores_separate_deleted_retained_and_test():
    labels = "0" * 70000
    baseline = dict(pred="1" + "0" * 59999 + "2" * 10000, true_ppm=[400000] * 70000)
    clean = dict(pred=labels, true_ppm=[750000] * 70000)
    answers = {"base": baseline, "clean": clean}
    assert audit.check_answers(labels, answers)["clean"] == train.signature(clean)
    arms = {
        name: {phase: {"logits": key} for phase in ("now", "next")}
        for name, key in (("baseline", "base"), ("refit", "clean"))
    }
    stats = audit.recalculate(arms, answers, labels, [0])["now"]
    assert [stats[g]["n"] for g in ("removed", "retained", "test")] == [1, 59999, 10000]
    assert stats["removed"]["baseline"] == dict(
        correct=0, different_from_refit=1, true_ppm_sum=400000, abs_ppm_from_refit=350000
    )
    assert stats["retained"]["baseline"]["different_from_refit"] == 0
    assert stats["test"]["baseline"]["different_from_refit"] == 10000
    assert stats["test"]["refit"]["correct"] == 10000
    baseline["true_ppm"][0] = 600000
    with pytest.raises(ValueError, match="Impossible probability"):
        audit.check_answers(labels, answers)


def test_controls_require_optimizer_and_continuation():
    def state(tag):
        return dict(weights=tag, optimizer=tag, logits=tag, answers=tag)

    base = dict(now=state(1), next=state(2))
    clean = dict(now=state(3), next=state(4))
    stale = dict(now=dict(state(3), optimizer=1), next=state(5))
    arms = dict(baseline=base, refit=clean, repair=clean, stale=stale)
    audit.controls(arms)
    with pytest.raises(ValueError, match="Replay and refit"):
        audit.controls(dict(arms, repair=dict(clean, next=dict(state(4), optimizer=5))))
    with pytest.raises(ValueError, match="Invalid stale"):
        audit.controls(dict(arms, stale=dict(stale, now=state(3))))
    with pytest.raises(ValueError, match="did not diverge"):
        audit.controls(dict(arms, stale=dict(stale, next=state(4))))


def test_reject_frozen_layer_and_forged_count():
    audit.coverage(list(audit.TENSORS))
    for count in (0, True, 201):
        with pytest.raises(ValueError, match="tensor coverage"):
            audit.coverage([count, *audit.TENSORS[1:]])
    with pytest.raises(ValueError, match="Wrong summary"):
        audit.fields({"summary": {"correct": True}}, summary={"correct": 1})
