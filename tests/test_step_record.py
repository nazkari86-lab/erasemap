import json
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from erasemap.rank_replay import compare
from erasemap.step_record import open_record, record_updates, reviewed
from experiments.run_step_budget import order, score
from scripts.verify_step_record import verify


class Optimizer:
    def register_step_pre_hook(self, func):
        self.start = func
        return SimpleNamespace(remove=lambda: setattr(self, "start", None))

    def register_step_post_hook(self, func):
        self.finish = func
        return SimpleNamespace(remove=lambda: setattr(self, "finish", None))


def train(n):
    opt = Optimizer()
    with record_updates(opt, Ed25519PrivateKey.generate()) as event:
        for _ in range(n):
            opt.start()
            opt.finish()
        with pytest.raises(ValueError):
            event.seal("copy")
    assert opt.start is None and opt.finish is None
    return event


def test_checkpoint_seal_independent_of_rank_window(monkeypatch):
    from erasemap import model_seal

    key = Ed25519PrivateKey.generate()
    monitor = Ed25519PrivateKey.generate()
    state = dict(model="a"*64, optimizer="b"*64, layout="c"*64)
    monkeypatch.setattr(model_seal, "snapshot", lambda *_: state)
    for steps in (0, 1, 127):
        opt = Optimizer()
        window = record_updates(opt, key, model=object(), architecture="arch")
        if not steps:
            with pytest.raises(ValueError), window:
                pass
            continue
        with window as event:
            for _ in range(steps):
                opt.start()
                opt.finish()
        with pytest.raises(ValueError):
            event.seal("v")
        seal = json.loads(event.seal_state("v", monitor.public_key()))
        assert model_seal.read_seal(seal, event.pin)["steps"] == steps
        with pytest.raises(ValueError):
            open_record(json.dumps(seal), event.pin, "v")


def test_broken_windows_and_seal():
    for n in (0, 1, 4):
        with pytest.raises(ValueError):
            train(n)
    opt = Optimizer()
    with pytest.raises(ValueError), record_updates(opt, Ed25519PrivateKey.generate()) as event:
        opt.start()
    with pytest.raises(ValueError):
        event.seal("copy")
    with pytest.raises(RuntimeError), record_updates(opt, Ed25519PrivateKey.generate()) as event:
        for _ in range(2):
            opt.start()
            opt.finish()
        raise RuntimeError
    with pytest.raises(ValueError):
        event.seal("copy")
    assert opt.start is opt.finish is None
    record = train(2)
    with pytest.raises(ValueError):
        record.seal(" ")
    record.seal("copy")
    with pytest.raises(ValueError):
        record.seal("again")


def test_strict_record():
    event = train(3)
    text = event.seal("copy").decode()
    assert open_record(text, event.pin, "copy")["steps"] == 3
    for pin in ("", "0" * 97, train(2).pin, train(2).pin[:64] + event.pin[64:]):
        with pytest.raises(ValueError):
            open_record(text, pin, "copy")
    with pytest.raises(ValueError):
        open_record(text, event.pin, "other")
    for raw in ("", text * 20, "[]", text.replace("{", '{"steps":3,', 1)):
        with pytest.raises(ValueError):
            open_record(raw, event.pin, "copy")
    for change in (
        dict(steps=True),
        dict(steps=2),
        dict(steps=3.0),
        dict(steps=4),
        dict(copy="other"),
        dict(signature="00" * 64),
        dict(signature=[]),
        dict(extra=True),
    ):
        with pytest.raises(ValueError):
            open_record(json.dumps(dict(json.loads(text), **change)), event.pin, "copy")


@pytest.mark.parametrize("steps,status", [(2, "UNUSUAL"), (3, "INCONCLUSIVE")])
def test_portable_check(steps, status):
    groups = [[[0, 0]] * 20, [[1, 1]] * 20]
    report = dict(
        schema="erasemap.live-rank.v1",
        live="new",
        copy="copy",
        calls=4,
        input_digest="sha256:" + "0" * 64,
        baseline=[0, 0],
        observed=[1, 1],
        calibration=groups,
        tolerance=1,
        **compare(groups, [1, 1], 1),
    )
    r = train(steps)
    raw = r.seal("copy").decode()
    data = reviewed(report, r.pin, raw)
    assert verify(json.dumps(data), r.pin) == status
    for change in (
        dict(status="OK"),
        dict(before=dict(report, tolerance=True)),
        dict(selected={}),
        dict(extra="bad"),
        dict(pin_hash="fake"),
    ):
        with pytest.raises(ValueError):
            verify(json.dumps(dict(data, **change)), r.pin)
    with pytest.raises(ValueError):
        verify(json.dumps(data), train(2).pin)
    with pytest.raises(ValueError):
        reviewed(dict(report, ranks=[report["ranks"][0]] * 2), r.pin, raw)


def test_blind_choice_and_dropout():
    visible = [(1, 1), (2, 1), (3, 2), (1, 3), (1, 2), (4, 1), (1, 4)]
    ranking = order(visible)
    assert ranking["sorted"] == [1, 4, 3, 5, 6]
    events = [(pair, ("x", 1, 0)) for pair in visible]
    assert score(events, ranking["sorted"])["all"]["fault"] == 4
    after = score(events, ranking["sorted"], True)["all"]
    assert (after["missing"], after["ambiguous"], after["fault"]) == (1, 1, 3)
    assert score(events, [])["all"]["fault"] == 1
