import json

import pytest

from erasemap.publication import recommend, schedule
from erasemap.transition import example


def test_decision_conditions():
    single = schedule([[7, 4]], [[2, 1]], 1)
    assert recommend(single)["mode"] == "STOP"
    assert recommend(single, complete=True)["mode"] == "ORDERED"
    assert recommend(single, complete=True, exact=False, shadow=True)["mode"] == "SWITCH"
    assert recommend(single, complete=True, consistent=False, shadow=True)["mode"] == "STOP"
    changed = schedule([[7, 4]], [[2, 3]], 1)
    assert recommend(changed, complete=True)["mode"] == "STOP"
    assert recommend(changed, complete=True, shadow=True)["mode"] == "SWITCH"
    with pytest.raises(ValueError):
        recommend(single, complete=1)


def test_group_requires_atomic_write():
    conflict = schedule([[8, 6], [6, 8]], [[4, 2], [2, 4]], 1)
    assert recommend(conflict, complete=True)["mode"] == "STOP"
    assert recommend(conflict, complete=True, shadow=True)["mode"] == "SWITCH"
    assert recommend(conflict, complete=True, atomic_limit=2)["mode"] == "ORDERED"


def test_live_index_examples():
    a = example(161)
    assert a["edges"] == [[2375, 446]]
    assert a["ordinary"][1]["tops"][0][-1] == 2375
    assert a["planned"][0]["tops"] == a["planned"][-1]["tops"]
    assert example(1)["joint"] == [[446, 3712]]


def test_connect_qdrant_without_extra_fields(monkeypatch):
    from erasemap.live_audit_panel import AuditPanel
    from erasemap.live_external_audit import ExternalAudit

    monkeypatch.setattr(ExternalAudit, "check_qdrant_schema", lambda *args: None)
    panel = AuditPanel(None)
    opts = panel.connect_qdrant(
        dict(
            url="http://127.0.0.1:6333",
            key="",
            collection="a",
            restored="",
            field="subject_id",
            subject_type="keyword",
            fields="",
            vectors="no",
        )
    )
    assert opts["qdrant"] == ["a"] and not opts["vectors"]


def test_panel_report_includes_both_models():
    from erasemap.training_audit import joint

    d = joint(1, 1, 17, 16, False)
    assert d["rows"] == dict(before=347, after=0, restored=347, protected=0, retained=6622)
    assert d["comparisons"]["old"]["next_changed_labels"] == 50
    assert d["neural"]["results"]["stale"]["after"] == 8
    assert d["neural"]["results"]["replay"]["exact"]


def test_signed_training_record_binds_identity(monkeypatch):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from erasemap import model_seal
    from erasemap.step_record import record_updates

    class Handle:
        def remove(self):
            pass

    class Train:
        def register_step_pre_hook(self, before):
            self.pre = before
            return Handle()

        def register_step_post_hook(self, after):
            self.post = after
            return Handle()

    state = dict(model="a" * 64, layout="b" * 64, optimizer="c" * 64)
    monkeypatch.setattr(model_seal, "snapshot", lambda *args: state)
    trainer = Ed25519PrivateKey.generate()
    monitor = Ed25519PrivateKey.generate()
    opt = Train()
    with record_updates(opt, trainer, model=object(), architecture="test") as record:
        opt.pre()
        opt.post()
    proof = json.loads(record.seal_state("test", monitor.public_key()))
    assert model_seal.read_seal(proof, record.pin)["state"] == state
    with pytest.raises(ValueError):
        model_seal.read_seal(dict(proof, steps=2), record.pin)
