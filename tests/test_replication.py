import json
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from scripts import check_replication as replay


def files(names=replay.RESULTS):
    return {name: (replay.REFERENCE / name).read_bytes() for name in names}


def bundle(path, items):
    with ZipFile(path, "w", compression=ZIP_DEFLATED) as archive:
        for name, data in items.items():
            archive.writestr(name, data)
    return path


def test_reference_and_github_archives(tmp_path):
    result = replay.check()
    assert result["verdict"] == "PASS"
    assert (result["cases"], result["queries"], result["states"]) == (160, 913, 12368)
    assert result["joint_updates"] == 43
    trial = bundle(tmp_path / "result.zip", files())
    plans = bundle(tmp_path / "plans.zip", files(replay.PLANS))
    assert replay.check(trial, plans=plans) == result
    assert set(tmp_path.iterdir()) == {trial, plans}


@pytest.mark.parametrize("name", replay.RESULTS)
def test_changed_files_fail_even_if_summary_claims_success(tmp_path, name):
    items = files()
    if name == "report.json":
        report = json.loads(items[name])
        report["records"][-1]["required"] += 1
        items[name] = (json.dumps(report, indent=2) + "\n").encode()
    elif name == "seed.txt":
        items[name] = b"42\n"
    else:
        items[name] += b" "
    with pytest.raises(ValueError, match=name):
        replay.check(bundle(tmp_path / "result.zip", items))


@pytest.mark.parametrize("name", replay.PLANS)
def test_mismatch_with_earlier_upload(tmp_path, name):
    earlier = files(replay.PLANS)
    earlier[name] += b" "
    with pytest.raises(ValueError, match="Changed after freezing"):
        replay.check(plans=bundle(tmp_path / "plans.zip", earlier))


def test_wrong_pins_do_not_fall_back_to_saved_report():
    with pytest.raises(ValueError, match="manifest"):
        replay.check(commit="0" * 64)
    with pytest.raises(ValueError, match="predictions"):
        replay.check(frozen="0" * 64)


def test_missing_unexpected_and_duplicate_zip_members(tmp_path):
    trial = tmp_path / "result.zip"
    items = files()
    del items["report.json"]
    with pytest.raises(ValueError, match="Missing"):
        replay.check(bundle(trial, items))
    with pytest.raises(ValueError, match="unexpected"):
        replay.check(bundle(trial, {**files(), "../test": b"unused"}))
    bundle(trial, files())
    with pytest.warns(UserWarning, match="Duplicate"), ZipFile(trial, "a") as archive:
        archive.writestr("seed.txt", b"1\n")
    with pytest.raises(ValueError, match="duplicate"):
        replay.check(trial)


def test_oversized_or_noncanonical_seed(tmp_path):
    for seed in (b"042\n", b"-1\n", f"{2**128}\n".encode(), b"0" * (replay.MAX_FILE + 1)):
        trial = bundle(tmp_path / "bad.zip", {**files(), "seed.txt": seed})
        with pytest.raises(ValueError, match=r"seed.txt|Oversized"):
            replay.check(trial)


def test_series_is_pinned_and_does_not_accept_partial_draws(tmp_path):
    draws = json.loads((replay.REFERENCE / "draws.json").read_bytes())
    path = tmp_path / "draws.json"
    path.write_text(json.dumps(draws[:-1]))
    with pytest.raises(ValueError, match=r"draws\.json"):
        replay.check_series(path)


def test_series_identifies_inconsistent_run(monkeypatch, tmp_path):
    draws = json.loads((replay.REFERENCE / "draws.json").read_bytes())
    draws[0]["report"] = "0" * 64
    path = tmp_path / "draws.json"
    path.write_text(json.dumps(draws))
    monkeypatch.setattr(replay, "DRAWS", replay.fingerprint(path.read_bytes()))
    with pytest.raises(ValueError, match=f"Run {draws[0]['run']}: report.json"):
        replay.check_series(path)
