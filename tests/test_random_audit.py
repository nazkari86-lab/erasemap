import json
import shutil
from hashlib import sha256
from pathlib import Path

import pytest

from scripts import audit_random77 as audit
from scripts.review_random77 import analyze

PRIMARY = audit.D / "random-single-71"


def change(dst, key, edit):
    filename = key + ".json"
    record = audit.read(dst / filename)
    edit(record)
    raw = json.dumps(record).encode()
    (dst / filename).write_bytes(raw)
    src = audit.read(dst / "source.json")
    src["files"][filename] = sha256(raw).hexdigest()
    (dst / "source.json").write_text(json.dumps(src))


def test_unchanged_predictions_are_not_sufficient():
    for mode, seed in (("topics", 37), ("early", 71)):
        output = audit.score(audit.D / f"random-{mode}-{seed}", seed, mode)
        diff = output["comparison"]
        assert diff["changed_predictions"] == {"now": 0, "next": 0}
        assert diff["status"] == "REPAIR_MISMATCH"
        assert diff["differences"]["now"] == ["weights", "optimizer", "logits"]
        assert analyze(audit.D.parent, mode, seed, False)[5:8] == [0, 0, 0]


def test_reject_wrong_trial(tmp_path):
    folder = shutil.copytree(PRIMARY, tmp_path / "trial")
    with pytest.raises(ValueError, match="Mismatched run"):
        audit.score(folder, 13, "single")
    with (folder / "repair.json").open("ab") as target:
        target.write(b" ")
    with pytest.raises(ValueError, match="Altered CPU"):
        audit.score(folder, 71, "single")


@pytest.mark.parametrize(
    ("mutate", "msg"),
    [
        (lambda r: r["common"].update(excluded=[0]), "Training inputs"),
        (lambda r: r["fit"].update(steps=0), "Work accounting"),
        (lambda r: r["fit"].update(seconds=-2), "Invalid time"),
        (lambda r: r.update(stale_gap=float("nan")), "Non-finite"),
        (lambda r: r["stale_now"].update(optimizer=r["now"]["optimizer"]), "Control not isolated"),
        (lambda r: r["coverage"].update(layers=11), "Frozen layer"),
        (lambda r: r["now"].update(correct=0), "Test count"),
    ],
)
def test_forged_input_even_after_rehash(tmp_path, mutate, msg):
    folder = shutil.copytree(PRIMARY, tmp_path / "trial")
    change(folder, "repair", mutate)
    with pytest.raises(ValueError, match=msg):
        audit.score(folder, 71, "single")


def test_no_passing_off_primary_as_repeat(tmp_path):
    folder = shutil.copytree(PRIMARY, tmp_path / "trial")
    with pytest.raises(ValueError, match="Wrong run"):
        audit.score(folder, 71, "single", True)
    original = Path(audit.D / "summary.json").read_bytes()
    assert (
        sha256(original).hexdigest()
        == "d55e4f24434647da8ee51ceff1cc55c03b7e444e36f1e682f4b270c82f990883"
    )


def test_cli_explains_hidden_disagreement(capsys):
    from erasemap.cli import main

    for case, exit_code in (("random-topics-37", 3), ("random-single-71", 0)):
        paths = [str(audit.D / case / f"{arm}.json") for arm in ("repair", "refit")]
        assert main(["compare-replay", "--explain", *paths]) == exit_code
        text = capsys.readouterr().out
        assert "3080" in text and "физическое" in text
        assert ("Одинаковые ответы" in text) == bool(exit_code)


def test_cannot_combine_primary_and_repeat():
    from erasemap.replay_audit import compare

    a, b = (audit.read(PRIMARY / f"{k}.json") for k in ("repair", "refit"))
    b["technical"] = {"threads": 1}
    with pytest.raises(ValueError, match="Incompatible"):
        compare(a, b)


def test_repeated_logit_hash_cannot_change_predictions():
    from erasemap.replay_audit import compare

    folder = audit.D / "repeat-single-13"
    a, b = (audit.read(folder / f"{k}.json") for k in ("repair", "refit"))
    assert a["next"]["pred"] != a["now"]["pred"]
    for report in (a, b):
        report["next"]["logits"] = report["now"]["logits"]
    with pytest.raises(ValueError, match="logits"):
        compare(a, b)


@pytest.mark.parametrize(
    ("edit", "match"),
    [
        (lambda r: r.update(checkpoint={}), "checkpoint"),
        (
            lambda r: r["common"]["continuation"].__setitem__(0, r["common"]["excluded"][0]),
            "Continuation",
        ),
        (lambda r: r["next"].update(weights=r["now"]["weights"]), "update"),
        (lambda r: r["next"].update(optimizer=r["now"]["optimizer"]), "update"),
        (lambda r: r["next"].update(logits=r["now"]["logits"]), "logits"),
    ],
)
def test_offline_reviewer_rejects_rehashed_clones(tmp_path, edit, match):
    base = tmp_path / "random77"
    base.mkdir()
    (tmp_path / "bank77").mkdir()
    for name in ("lengths.json", "source.json"):
        shutil.copy(audit.D.parent / "bank77" / name, tmp_path / "bank77" / name)
    folder = shutil.copytree(audit.D / "repeat-single-13", base / "repeat-single-13")
    for f in ("pulse.json", "repeat.json"):
        shutil.copy(audit.D / f, base / f)
    for name in ("repair", "refit"):
        change(folder, name, edit)
    with pytest.raises(ValueError, match=match):
        analyze(tmp_path, "single", 13, True)
