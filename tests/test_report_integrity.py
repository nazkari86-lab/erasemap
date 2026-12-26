import io
from email.message import Message

import pytest

from erasemap import live_audit_panel as ui
from erasemap import live_external_audit as api
from erasemap.live_stores import StoreError
from erasemap.overview import overview


@pytest.mark.parametrize(
    "status,headers",
    [
        (206, {}),
        (200, {"Content-Length": "11"}),
        (200, {"Content-Range": "bytes 0-1/9"}),
        (202, {}),
    ],
)
def test_partial_json(monkeypatch, status, headers):
    def response(*args, **kwargs):
        stream = io.BytesIO(b"{}")
        stream.status = status
        stream.headers = Message()
        for key, value in headers.items():
            stream.headers[key] = value
        return stream

    monkeypatch.setattr(api._OPENER, "open", response)
    with pytest.raises(StoreError):
        api._service_json("http://127.0.0.1:6000", "Authorization", "")


def test_recovery_identity(monkeypatch):
    panel = ui.AuditPanel(None)
    url = "http://127.0.0.1:6301"
    panel.connect_model(
        dict(
            live_url=url + "/main",
            copy_url=url + "/copy",
            restore_url=url + "/restore",
            live_key="",
            copy_key="",
            restore_key="",
        )
    )
    panel.save_probes(
        dict(
            subject="A",
            input_type="text",
            target="one",
            target_rule="equals",
            target_value="old",
            control="two",
            control_rule="equals",
            control_value="stable",
        )
    )
    active = "v1"
    copy_value = "gone"

    def service(endpoint, header, key, body, **kwargs):
        if endpoint.endswith("/restore"):
            return dict(slot=body["slot"], model_version="B", predict_url=url + "/" + body["slot"])
        return dict(
            model_version=active if endpoint.endswith("/main") else "B",
            predictions=["gone" if endpoint.endswith("/main") else copy_value, "stable"],
        )

    monkeypatch.setattr(api, "_service_json", service)
    monkeypatch.setattr(ui, "_service_json", service)

    def status():
        return overview((), panel, "A", panel.revision)["status"]

    assert status() == "NO_SIGNAL_IN_SCOPE"
    panel.restore_model("A", "B")
    assert status() == "NO_SIGNAL_IN_SCOPE"
    copy_value = "different"
    report = overview((), panel, "A", panel.revision)
    assert report["issues"] == ["CHANGED"]
    assert report["observations"][0]["changed"] == 1
    assert "different" not in str(report)
    copy_value = "gone"
    active = "v2"
    assert status() == "INCOMPLETE"
    old = panel.revision
    with pytest.raises(StoreError):
        panel.restore_model("A", "C")
    assert panel.revision != old and "restored" not in panel.audit.model
    assert status() == "INCOMPLETE"


@pytest.mark.parametrize("value", ["other", 1, None, ["someone", "else"]])
def test_wrong_qdrant_subject(monkeypatch, value):
    def query(target, operation="", **payload):
        if not operation:
            return dict(payload_schema={"owner": {"data_type": "keyword"}})
        if "count" in operation:
            return {"count": 1}
        assert payload["with_payload"] == ["owner"]
        return {"points": [{"id": 10, "payload": {"owner": value}}]}

    monkeypatch.setattr(api.QdrantTarget, "query", query)
    item = api.QdrantTarget("http://127.0.0.1:6333", "items", "")
    audit = api.ExternalAudit({"live": item}, "owner", "keyword", {}, None)
    assert audit.observe("1", "qdrant", "live")["status"] == "UNVERIFIED"


def test_nested_owner():
    assert api._owner_matches({"users": [{"id": 1}, {"id": 2}]}, "users[].id", 2)
    assert not api._owner_matches({"users": [{"id": True}]}, "users[0].id", 1)
