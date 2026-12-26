import pytest

from scripts.check_latency import audit, load, read


def test_paired_records():
    ref = read("mac.json")
    doc = load("mac.json")
    assert audit(doc, "mac", ref, ref)["pooled"]["queries"] == 9240
    rows = doc["trials"][1]["records"]
    rows[0][5][1] += 1
    with pytest.raises(ValueError, match="Read count"):
        audit(doc, "mac", ref, ref)
    rows.pop(0)
    with pytest.raises(ValueError, match="Queries"):
        audit(doc, "mac", ref, ref)
