import json

import pytest

from erasemap.cli import main
from erasemap.predictions import compare, read
from scripts.vision_example import counts


def test_image_experiment():
    counts_by_type, samples = counts()
    assert counts_by_type == dict(corrected=25, lost=25, other=13)
    assert [s[1] for s in samples] == [34486, 273, 661, 12]


def test_cli_keeps_changed_wrong_answers(tmp_path, capsys):
    a, b = tmp_path / "a.csv", tmp_path / "b.csv"
    a.write_text("id,label,prediction\n1,A,A\n2,B,A\n3,C,B\n4,C,C\n")
    b.write_text("id,label,prediction\n3,C,A\n2,B,B\n1,A,C\n4,C,C\n")
    assert main(["prediction-changes", str(a), str(b)]) == 0
    assert json.loads(capsys.readouterr().out) == dict(
        n=4, before=2, after=2, changed=3, corrected=1, lost=1, other=1
    )


@pytest.mark.parametrize(
    "csv",
    [
        "",
        "id,label,prediction\n",
        "id,label,prediction\nx,1,1\nx,1,2",
        "id,label,prediction\n,1,1",
        "id,label,prediction\n1,,0",
        "id,label,prediction\na,b",
    ],
)
def test_bad_predictions(tmp_path, csv):
    path = tmp_path / "example.csv"
    path.write_text(csv)
    with pytest.raises(ValueError):
        read(path)


def test_reject_mismatched_truth():
    for after in ({"1": ("b", "a")}, {"2": ("a", "a")}, {}):
        with pytest.raises(ValueError):
            compare({"1": ("a", "a")}, after)


def test_exact_linux_image_report():
    from scripts.vision_example import D

    d = json.loads((D / "linux.json").read_bytes())
    run = d["runs"][1]
    a, b = run["baseline"], run["cases"]["single"]["arms"]["refit"]

    def labeled(s):
        guesses = d["answers"][s["now"]["logits"]]["pred"]
        return {i: (d["labels"][i], guesses[i]) for i in range(60000, 70000)}

    assert compare(labeled(a), labeled(b)) == dict(
        n=10000, before=8686, after=8686, changed=63, corrected=25, lost=25, other=13
    )


def test_text_mode_matches_image_experiment(tmp_path, capsys):
    x, y = tmp_path / "before.csv", tmp_path / "after.csv"
    x.write_text("id,label,prediction\n0,3,3\n1,3,0\n")
    y.write_text("id,label,prediction\n1,3,3\n0,3,0\n")
    assert main(["prediction-changes", str(x), str(y), "--explain"]) == 0
    assert "Число изменившихся ответов — 2." in capsys.readouterr().out
