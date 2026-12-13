from pathlib import Path

import pytest

from erasemap.live_external_audit import _service_json
from erasemap.live_model_demo import _artifact, _deployment
from erasemap.live_stores import StoreError


def test_checkpoint_is_read_from_disk_and_served_without_replacing_live(tmp_path: Path) -> None:
    live_version, _ = _artifact({"intercept": 1.0, "slope": 0.0})
    old_version, raw = _artifact({"intercept": 2.0, "slope": 0.0})
    checkpoint = tmp_path / f"{old_version}.json"
    checkpoint.write_bytes(raw)
    with _deployment(live_version, {"intercept": 1.0, "slope": 0.0}, checkpoint) as origin:

        def restored(slot: str) -> dict[str, object]:
            return _service_json(
                f"{origin}/restore",
                "Authorization",
                "",
                {"checkpoint": old_version, "slot": "erasemap-restore-" + slot * 32},
            )

        response = restored("a")
        assert response["model_version"] == old_version
        url = response["predict_url"]
        assert isinstance(url, str)
        expected = {"model_version": old_version, "predictions": [2.0]}
        assert _service_json(url, "Authorization", "", {"inputs": [2024]}) == expected

        checkpoint.write_bytes(b'{"intercept":3.0,"slope":0.0}')
        with pytest.raises(StoreError, match="400"):
            restored("b")
        assert _service_json(url, "Authorization", "", {"inputs": [2024]}) == expected
        assert _service_json(f"{origin}/predict", "Authorization", "", {"inputs": [2024]}) == {
            "model_version": live_version,
            "predictions": [1.0],
        }
