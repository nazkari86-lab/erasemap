"""Black-box tests using synthetic fixtures only."""
import json
import shutil
import subprocess
import sys

import pytest


def run(*args):
    return subprocess.run([sys.executable, "-S", "-m", "scripts.heldout_z3", *args],
                          capture_output=True, text=True, check=False)


def fixture():
    case = {"id": "fixture", "old": [[8, 6, 0], [4, 2, 0], [9, 1, 0], [2, 2, 0]],
            "clean": [[4, 2, 0], [8, 6, 0], [1, 9, 7], [2, 2, 0]], "k": 1}
    result = {"id": "fixture", "groups": [[0, 1], [2]], "included": [0, 1, 3],
              "excluded": [2], "vulnerable": [0, 1]}
    return [case], {"commit": "a" * 64, "results": [result]}


def audit(tmp_path, cases, predictions):
    a, b = tmp_path / "cases.json", tmp_path / "predictions.json"
    a.write_text(json.dumps(cases), encoding="utf-8")
    b.write_text(json.dumps(predictions), encoding="utf-8")
    return run("audit", str(a), str(b))


def test_generation():
    seed = "12" * 32
    first = run("make", seed)
    assert first.returncode == 0
    assert first.stdout == run("make", seed).stdout
    assert first.stdout != run("make", "34" * 32).stdout
    cases = json.loads(first.stdout)
    assert len(cases) == len({c["id"] for c in cases}) == 200
    for c in cases:
        assert 1 <= len(c["old"]) <= 12
        assert 1 <= len(c["old"][0]) <= 7
        k = c["k"]
        def top(row):
            return sorted(range(len(row)), key=lambda p: (-row[p], p))[:k]
        assert any(set(top(x)) == set(top(y)) for x, y in zip(c["old"], c["clean"]))
    assert run("make", "bad").returncode != 0


@pytest.mark.skipif(shutil.which("z3") is None, reason="z3 executable unavailable")
def test_valid_cycle(tmp_path):
    cases, predictions = fixture()
    proc = audit(tmp_path, cases, predictions)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    report = json.loads(proc.stdout)
    assert report["verdict"] == "PASS"
    assert report["widths"] == {"2": 1}
    assert report["counts"]["controls"] == 1
    assert report["records"][0]["changed"] == [0, 1, 2]


@pytest.mark.skipif(shutil.which("z3") is None, reason="z3 executable unavailable")
@pytest.mark.parametrize("field,value", [
    ("groups", [[0], [1], [2]]),
    ("groups", [[0, 1], [1, 2]]),
    ("groups", [[0, 1]]),
    ("groups", [[0, 1], [True]]),
    ("included", [0, 1]),
    ("excluded", []),
    ("vulnerable", [0]),
    ("id", "wrong"),
])
def test_tampered_answer(tmp_path, field, value):
    cases, predictions = fixture()
    predictions["results"][0][field] = value
    proc = audit(tmp_path, cases, predictions)
    assert proc.returncode != 0
    assert json.loads(proc.stdout)["verdict"] == "FAIL"


@pytest.mark.skipif(shutil.which("z3") is None, reason="z3 executable unavailable")
def test_safe_but_nonminimal(tmp_path):
    cases, predictions = fixture()
    cases[0]["old"][1] = cases[0]["old"][0][:]
    cases[0]["clean"][1] = cases[0]["clean"][0][:]
    predictions["results"][0]["groups"] = [[0, 1], [2]]
    proc = audit(tmp_path, cases, predictions)
    assert proc.returncode != 0
    assert "nonminimal" in json.loads(proc.stdout)["error"]


@pytest.mark.skipif(shutil.which("z3") is None, reason="z3 executable unavailable")
def test_tie_and_unchanged_case(tmp_path):
    cases, predictions = fixture()
    cases[0]["old"].append([2, 2, 0])
    cases[0]["clean"].append([4, 3, 0])
    result = predictions["results"][0]
    result["included"].append(4)
    result["vulnerable"].append(4)
    cases.append({"id": "unchanged", "old": [[1, 1]], "clean": [[1, 1]], "k": 1})
    predictions["results"].append({"id": "unchanged", "groups": [], "included": [0],
                                    "excluded": [], "vulnerable": []})
    proc = audit(tmp_path, cases, predictions)
    assert proc.returncode == 0, proc.stdout
    assert json.loads(proc.stdout)["widths"] == {"0": 1, "2": 1}


def test_bad_commit_and_duplicate_keys(tmp_path):
    cases, predictions = fixture()
    predictions["commit"] = "bad"
    assert audit(tmp_path, cases, predictions).returncode != 0
    path = tmp_path / "duplicate.json"
    path.write_text('{"commit":"a","commit":"b","results":[]}', encoding="utf-8")
    proc = run("audit", str(tmp_path / "cases.json"), str(path))
    assert proc.returncode != 0
    assert "duplicate" in json.loads(proc.stdout)["error"]
