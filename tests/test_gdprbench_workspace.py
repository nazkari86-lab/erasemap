from __future__ import annotations

import hashlib
import io
import tarfile
from pathlib import Path

import pytest

from experiments import run_gdprbench_workspace as adapter


def test_pinned_delete_projection_compares_replay_and_retained_payloads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A tiny source-shaped fixture exercises the archive reader offline. The live
    # experiment independently checks the real upstream archive with its pinned digests.
    sources = {
        adapter.PROFILE: (
            b"readproportion=0.8\ndeleteproportion=0.2\n"
            b"recordcount=100\noperationcount=100\n"
            b"purcount=25\nusrcount=100\nobjcount=100\ndeccount=2\n"
            b"aclcount=10\nshrcount=10\nsrccount=10\ncatcount=10\n"
        ),
        adapter.WORKLOAD: (
            b'FIELD_LENGTH_PROPERTY_DEFAULT = "100";\n'
            b'case 1: fieldnames.add("TTL"); Arrays.asList("30", "10000");\n'
        ),
        adapter.ZIPF: (
            b"USED_ZIPFIAN_CONSTANT = 0.99;\n"
            b"ZETAN = 26.46902820178302;\n"
            b"ITEM_COUNT = 10000000000L;\n"
        ),
    }
    digests = {name: hashlib.sha256(source).hexdigest() for name, source in sources.items()}
    monkeypatch.setattr(adapter, "MEMBER_HASHES", digests)
    archive_path = tmp_path / "upstream.tar.gz"
    with tarfile.open(archive_path, "w:gz") as archive:
        for name, contents in sources.items():
            member = tarfile.TarInfo(f"GDPRbench-{adapter.UPSTREAM_COMMIT}/{name}")
            member.size = len(contents)
            archive.addfile(member, io.BytesIO(contents))

    result = adapter.run(
        archive_path,
        tmp_path,
        seed=42,
        records=100,
        operations=100,
        bind_backup=True,
    )
    workload = result["workload"]
    assert workload["delete_requests"] == 20
    erased = workload["distinct_subjects_erased"]
    assert 0 < erased < workload["delete_requests"]
    assert workload["operations_not_run"] == {"read": 80}
    arms = result["arms"]
    source_only = arms["sqlite_source_only"]
    assert source_only["before_replay"]["records"]["target_rows_present"] == 0
    assert source_only["source_rows_recreated"] == erased
    for name in ("erasemap", "sqlite_all_three_stores"):
        assert arms[name]["source_rows_recreated"] == 0
        assert all(
            store
            == {
                "target_rows_present": 0,
                "retained_rows_expected": 100 - erased,
                "retained_rows_exact": 100 - erased,
                "unexpected_rows": 0,
            }
            for store in arms[name]["after_replay"].values()
        )
    assert arms["erasemap"]["post_replay_verdicts"] == {"COMPLETE_WITHIN_ENVELOPE": erased}
    assert result["erasemap_complete_verdicts_with_target_residue"] == 0
    restore = result["full_file_restore"]
    for raw in ("raw_open", "raw_sqlite_backup_copy"):
        assert all(
            store["target_rows_present"] == erased
            for store in restore[raw]["physical_rows"].values()
        )
    guarded = restore["erasemap_guarded"]
    assert guarded["result"]["tombstones_applied"] == erased
    assert guarded["before_replay"] == guarded["after_replay"] == arms["erasemap"]["after_replay"]
    assert guarded["replay_eligible_rows"] == 100 - erased
    assert guarded["proofs"]["verdicts"] == {"COMPLETE_WITHIN_ENVELOPE": erased}
    assert guarded["proofs"]["complete_verdicts_with_target_residue"] == 0
    offline = result["offline_recovery"]
    assert offline["earlier_signed_journal_rejected"] is True
    assert offline["modified_backup_rejected"] is True
    assert offline["result"]["verified_backup_sha256"].startswith("sha256:")
    assert offline["before_replay"] == offline["after_replay"] == guarded["after_replay"]
    assert offline["proofs"]["verdicts"] == {"COMPLETE_WITHIN_ENVELOPE": erased}
    assert not (tmp_path / "erasemap.sqlite").exists()

    digests[adapter.PROFILE] = "0" * 64
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        adapter.load_sources(archive_path)
