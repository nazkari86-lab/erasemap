from __future__ import annotations

import json
from pathlib import Path
from shutil import copyfile

import pytest

from scripts.verify_recovery_receipt import (
    BASELINE,
    KIT_MANIFEST,
    REQUIRED,
    VERSION,
    digest,
    expected_fields,
    package_files,
    verify_receipt,
)


def test_receipt_rejects_changed_result_and_untrusted_baseline(tmp_path: Path) -> None:
    root = tmp_path / "kit"
    root.mkdir()
    for name in REQUIRED:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    copyfile(Path("benchmark/results/recovery-comparators-v1.json"), root / BASELINE)
    (root / VERSION).write_text("1" * 40)
    wheels = root / "wheelhouse"
    wheels.mkdir()
    (wheels / "erasemap-0.6.0.dev12-py3-none-any.whl").write_bytes(b"test fixture")
    images = {
        "qdrant_manifest": "sha256:" + "1" * 64,
        "qdrant_config": "sha256:" + "2" * 64,
        "redis_manifest": "sha256:" + "3" * 64,
        "redis_config": "sha256:" + "4" * 64,
        "archive_sha256": "5" * 64,
    }
    (root / "images" / "manifest.json").write_text(json.dumps({"arm64": images}))
    manifest = {
        "files": {name: digest(root / name) for name in sorted(package_files(root))},
        "commit": "1" * 40,
        "version": "0.6.0.dev12",
    }
    (root / KIT_MANIFEST).write_text(json.dumps(manifest))
    observed = json.loads((root / BASELINE).read_text())
    observed.update(qdrant_image=images["qdrant_config"], redis_image=images["redis_manifest"])
    report = tmp_path / "report.json"
    report.write_text(json.dumps(observed))
    receipt = tmp_path / "receipt.json"
    receipt.write_text(json.dumps(expected_fields(root, report, "arm64")))

    valid = verify_receipt(root, report, receipt, received_sha256=digest(receipt))
    assert valid["case_count"] == 12
    assert valid["source_commit"] == "1" * 40
    report.write_text(report.read_text() + "\n")
    with pytest.raises(ValueError, match="report_sha256"):
        verify_receipt(root, report, receipt)
    observed["trials"][0]["observations"]["primary_present"] = 0
    report.write_text(json.dumps(observed))
    with pytest.raises(ValueError, match="trials"):
        expected_fields(root, report, "arm64")
    with pytest.raises(ValueError, match="ранее полученной"):
        verify_receipt(root, report, receipt, received_sha256="0" * 64)
    (root / BASELINE).write_text("{}")
    with pytest.raises(ValueError, match=BASELINE):
        expected_fields(root, report, "arm64")
