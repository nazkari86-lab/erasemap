import subprocess

import pytest

from scripts import check_results


def test_launcher_reports_failed_check_and_runs_remaining_checks(capsys):
    steps = (("bad", "-c", "raise SystemExit('missing report')"), ("next", "-c", "pass"))
    assert check_results.run(steps) == 1
    text = capsys.readouterr().out
    assert "missing report" in text and "Пройдено 1 из 2" in text
    assert "согласуются" not in text


@pytest.mark.parametrize("checks", [(), (("slow", "-m", "fake"),)])
def test_launcher_no_vacuous_pass(monkeypatch, checks):
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired("slow", 300)

    monkeypatch.setattr(subprocess, "run", timeout)
    assert check_results.run(checks) == 1
