"""Test the offline review protocol with both the original and changed evidence."""

import json
import shutil
import subprocess
import sys
from hashlib import sha256
from pathlib import Path

import pytest

from experiments.domain_submit import predict
from scripts import domain_review as review

ROOT = Path(__file__).resolve().parents[1]
CASE = dict(histogram=[0, 2], zones=[[1], [1]], host_failures=[0, 0], zone_failures=1)
EMPTY = dict(CASE, zone_failures=2)


def pair(cases):
    raw = json.dumps(cases).encode()
    return predict(raw), sha256(raw).hexdigest()


def run(folder, *args, code=0):
    completed = subprocess.run(
        [sys.executable, "-IS", "domain_review.py", *args],
        cwd=folder,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == code, completed.stderr
    assert "Traceback" not in completed.stderr
    return completed.stdout.strip()


def prepare(folder, cases):
    for script in ("domain_oracle.py", "domain_review.py"):
        shutil.copy(ROOT / "scripts" / script, folder)
    (folder / "cases.json").write_text(json.dumps(cases), encoding="utf-8")
    sealed = run(folder, "seal", "cases.json")
    reply = predict((folder / "cases.json").read_bytes())
    (folder / "reply.json").write_text(json.dumps(reply), encoding="utf-8")
    frozen = run(folder, "freeze", "reply.json")
    return [
        "cases.json",
        "reply.json",
        "report.json",
        "--cases-sha256",
        sealed,
        "--reply-sha256",
        frozen,
    ]


def test_standalone_review_rebuilds_report_and_rejects_false_values(tmp_path):
    args = prepare(tmp_path, [CASE, EMPTY])
    assert "PASS" in run(tmp_path, "score", *args)
    path = tmp_path / "report.json"
    raw = path.read_bytes()
    report = json.loads(raw)
    assert report["positive_optima"] == report["zero_optima"] == 1
    assert [r["achieved"] for r in report["records"]] == [2, 0]
    assert report["cases_sha256"] == args[4]
    assert report["reply_sha256"] == args[6]
    assert "PASS" in run(tmp_path, "verify", *args)
    run(tmp_path, "score", *args, code=2)
    assert path.read_bytes() == raw
    for field, wrong in (("positive_optima", True), ("verdict", "FAIL"), ("records", [])):
        path.write_text(json.dumps({**report, field: wrong}), encoding="utf-8")
        run(tmp_path, "verify", *args, code=2)


def test_replacing_a_complete_pair_after_sealing_cannot_pass(tmp_path):
    args = prepare(tmp_path, [CASE])
    other = [dict(CASE, histogram=[0, 5])]
    (tmp_path / "cases.json").write_bytes(json.dumps(other).encode())
    (tmp_path / "reply.json").write_bytes(json.dumps(pair(other)[0]).encode())
    args[-1] = run(tmp_path, "freeze", "reply.json")
    run(tmp_path, "score", *args, code=2)
    assert not (tmp_path / "report.json").exists()


def test_digests_required_and_reply_compared_as_bytes(tmp_path):
    args = prepare(tmp_path, [CASE])
    run(tmp_path, "score", *args[:3], code=2)
    with (tmp_path / "reply.json").open("ab") as stream:
        stream.write(b" ")
    run(tmp_path, "score", *args, code=2)
    assert not (tmp_path / "report.json").exists()


def test_zero_only_and_incorrect_answer_have_distinct_exit_codes(tmp_path):
    args = prepare(tmp_path, [EMPTY])
    assert "INSUFFICIENT" in run(tmp_path, "score", *args, code=3)
    assert "INSUFFICIENT" in run(tmp_path, "verify", *args, code=3)
    path = tmp_path / "reply.json"
    changed = json.loads(path.read_bytes())
    changed["plans"][0]["saved"] = 1
    path.write_bytes(json.dumps(changed).encode())
    args[-1] = run(tmp_path, "freeze", "reply.json")
    args[2] = "bad.json"
    assert "FAIL" in run(tmp_path, "score", *args, code=1)
    assert "FAIL" in run(tmp_path, "verify", *args, code=1)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("saved", 5),
        ("weight", 4),
        ("replay", -100),
        ("capacity", True),
        ("zone_capacity", [1, False]),
        ("points", []),
        ("points", [True]),
    ],
)
def test_correct_objective_cannot_conceal_an_incorrect_claim(name, value):
    reply, digest = pair([CASE])
    reply["plans"][0][name] = value
    result = review.score([CASE], reply, digest)
    assert result["verdict"] == "FAIL"
    assert result["mismatches"][0]["errors"] == [name]


def test_accept_minimal_valid_placement_and_detect_an_inferior_one():
    reply, digest = pair([CASE])
    reply["plans"] = [dict(servers=[[[1]], [[1]]], saved=2)]
    assert review.score([CASE], reply, digest)["verdict"] == "PASS"
    reply["plans"] = [dict(servers=[[[1]], [[]]], saved=0)]
    report = review.score([CASE], reply, digest)
    assert report["records"][0]["errors"] == ["suboptimal"]
    assert report["verdict"] == "FAIL"


@pytest.mark.parametrize(
    "change",
    [
        {"zones": None},
        {"zones": [2]},
        {"histogram": None},
        {"histogram": []},
        {"histogram": [1, True]},
    ],
)
def test_bad_input_rejected_cleanly(change):
    with pytest.raises(ValueError):
        review.check_cases([{**CASE, **change}])


@pytest.mark.parametrize("raw", [b'{"a":1,"a":2}', b"NaN", b"Infinity", b"1e600"])
def test_reject_ambiguous_json(tmp_path, raw):
    path = tmp_path / "bad.json"
    path.write_bytes(raw)
    with pytest.raises(ValueError):
        review.read(path)


def test_candidate_does_not_overwrite_the_reply(tmp_path):
    src = tmp_path / "cases.json"
    src.write_bytes(json.dumps([CASE]).encode())
    dest = tmp_path / "reply.json"
    cmd = [sys.executable, "-m", "experiments.domain_submit", src, "--out", dest]
    subprocess.run(cmd, cwd=ROOT, check=True)
    data = dest.read_bytes()
    assert json.loads(data) == predict(src.read_bytes())
    src.write_bytes(json.dumps([EMPTY]).encode())
    assert subprocess.run(cmd, cwd=ROOT, check=False).returncode == 2
    assert data == dest.read_bytes()


def test_archive_replay_with_isolated_reviewer(tmp_path):
    from zipfile import ZipFile

    from scripts.build_reviewer import build

    path = tmp_path / "review.zip"
    build(path)
    with ZipFile(path) as archive:
        assert archive.testzip() is None
        assert len(archive.namelist()) == len(set(archive.namelist()))
        assert not any("erasemap/" in name.lower() for name in archive.namelist())
        archive.extractall(tmp_path)
    folder = tmp_path / "Review/domains"
    result = json.loads(run(folder, "archive", "review"))
    assert result == dict(
        verdict="PASS", cases=720, runs=6, positive_optima=654, zero_optima=66, mismatches=0
    )
    sample = sorted((folder / "review").glob("*/reply.json"))[0]
    sample.write_bytes(sample.read_bytes() + b" ")
    run(folder, "archive", "review", code=2)
    (folder / "review/index.json").write_bytes(b"[]")
    run(folder, "archive", "review", code=2)
    with pytest.raises(FileExistsError):
        build(path)
