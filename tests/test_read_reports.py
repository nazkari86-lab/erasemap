import pytest

from scripts import check_reads as report


def test_saved_reports():
    report.check()


@pytest.mark.parametrize("mutation", ["repeat", "omit", "impossible", "schedule", "legacy"])
def test_broken_series(mutation):
    data = report.read("mac.json")
    trial = data["trials"][0]
    rows = trial["records"]
    if mutation == "repeat":
        rows[-1] = rows[0]
    elif mutation == "omit":
        rows.pop()
    elif mutation == "impossible":
        rows[0][-1] = 78 - rows[0][1]
    elif mutation == "schedule":
        trial["removed"].reverse()
    else:
        data["legacy"][0]["records"][0][2] ^= 1
    with pytest.raises(ValueError):
        report.audit(data, "mac", report.read("pulse.json")["randomness"])


def test_cannot_skip_digest(monkeypatch):
    read = report.read

    def altered(name):
        doc = read(name)
        if name == "summary.json":
            del doc["digests"]["mac.json"]
        return doc

    monkeypatch.setattr(report, "read", altered)
    with pytest.raises(ValueError, match="Incomplete"):
        report.check()


def test_paired_errors_excludes_ambiguous_matches():
    trials = [
        {"records": [[1, 19, 1], [2, 1, 0], [3, 20, 0], [4, 2, 0]]},
        {"records": [[1, 58, 0], [2, 58, 1], [3, 76, 0], [4, 57, 0]]},
        {"records": [[1, 35, 1], [2, 60, 0], [3, 35, 1], [4, 19, 1]]},
    ]
    assert report.paired_errors(trials) == {(1, 0): 1}
