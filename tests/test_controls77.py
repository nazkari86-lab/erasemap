import io
import json
import zipfile

import pytest

from scripts.audit_bank77 import sha
from scripts.check_transition77 import check
from scripts.remote77 import archive
from scripts.verify77 import fixed_report, load


def test_reference_generation_not_changed():
    control = fixed_report("mac", load("source.json")["labels"])
    assert [t["centroid"]["correct"] for t in control] == [2748, 2742, 2746]
    for system in ("linux", "mac"):
        data = load(f"fixed-{system}.json")
        data["trials"][0]["after"]["C"] = "a" * 64
        with pytest.raises(ValueError, match="Refit"):
            fixed_report(system, load("source.json")["labels"], reference=data)


def test_hidden_queries():
    totals = check("mac")
    assert totals["reads"] == 4620 and totals["served"] == 0 and totals["raw"] == 140
    assert totals["unseen"] == 4534 and totals["eligible"] == 9061
    assert totals["restricted_known"] == 0 and totals["restricted_unseen"] == 19


def test_tampered_download(tmp_path):
    buf = io.BytesIO()
    name = "result.json"
    p = tmp_path / name
    p.write_bytes(b"{}")
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(name, p.read_bytes())
    raw = buf.getvalue()
    record = dict(zip="sha256:" + sha(raw), file=sha(p.read_bytes()))
    archive(raw, name, record, p)
    with pytest.raises(ValueError, match="Archive digest"):
        archive(raw + b"x", name, record, p)
    p.write_bytes(b'{"new":1}')
    with pytest.raises(ValueError, match="Report digest"):
        archive(raw, name, record, p)


def test_exposed_features_matter_even_with_same_model(tmp_path, capsys):
    from erasemap.cli import main
    from erasemap.cpu_profile import differences

    records = load("cpu.json")
    a, b = records["repair-71"], records["matched-71"]
    gap = differences(a, b)
    assert gap["same_model"] and "avx512f" in gap["only_first"]
    assert gap["status"] == "PROFILE_DIFFERENCE"
    for seed in (13, 37):
        assert (
            differences(records[f"repair-{seed}"], records[f"matched-{seed}"])["status"]
            == "PROFILE_MATCH"
        )
    one, two = tmp_path / "a", tmp_path / "b"
    one.write_text(json.dumps(a))
    two.write_text(json.dumps(b))
    assert main(["cpu-profile", str(one), str(two)]) == 3
    assert json.loads(capsys.readouterr().out) == gap
    assert main(["cpu-profile", str(one), str(one)]) == 0
    assert main(["cpu-profile", str(one)]) == 2


def test_wrong_feature_digest():
    from erasemap.cpu_profile import differences, profile

    first = profile("CPU", ["aa", "bb"])
    with pytest.raises(ValueError):
        differences(first, first | {"flags": ["aa"]})
    with pytest.raises(ValueError):
        profile("CPU", [])
    with pytest.raises(ValueError):
        profile("CPU", ["ab", "ab"])


def test_second_machine_transition():
    totals = check("linux")
    assert totals["reads"] == 4620 and totals["served"] == 0 and totals["raw"] == 139
    assert totals["unseen"] == 4533 and totals["eligible"] == 9061
    assert totals["restricted_known"] == 0 and totals["restricted_unseen"] == 18


def test_extra_trial_has_matching_cpu_and_unmodified_verdict(monkeypatch):
    from scripts import verify77

    assert verify77.followup()["seed"] == 71
    job = load("flags/job-71.json")
    monkeypatch.setattr(
        verify77, "load", lambda name: job if name == "flags/job-71.json" else load(name)
    )
    job["result"]["status"] = "INVALID"
    with pytest.raises(ValueError, match="Incorrect follow-up"):
        verify77.followup()
    job["flags"] = "a" * 64
    with pytest.raises(ValueError, match="CPU flags"):
        verify77.followup()
