from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import stage_external_evidence as staging


def git(repository: Path, *args: str) -> str:
    return subprocess.check_output(("git", "-C", str(repository), *args), text=True).strip()


def commit(repository: Path) -> str:
    git(repository, "add", "-A")
    git(repository, "-c", "commit.gpgsign=false", "commit", "-qm", "fixture")
    return git(repository, "rev-parse", "HEAD")


def write_submission(repository: Path, base: str, slug: str = "submission-a") -> Path:
    directory = repository / "external_results" / slug
    directory.mkdir(parents=True, exist_ok=True)
    for filename in staging.FILES:
        (directory / filename).write_text("{}\n")
    (directory / "manifest.json").write_text(json.dumps({"erasemap_commit": base}))
    return directory


@pytest.fixture
def repository(tmp_path: Path) -> tuple[Path, str]:
    path = tmp_path / "repository"
    path.mkdir()
    git(path, "init", "-q")
    git(path, "config", "user.email", "fixture@example.invalid")
    git(path, "config", "user.name", "Test Fixture")
    git(path, "config", "core.autocrlf", "false")
    (path / "README.md").write_text("baseline")
    return path, commit(path)


def test_cli_reads_committed_blobs_from_diverged_head(
    repository: tuple[Path, str], tmp_path: Path
) -> None:
    repo, common = repository
    (repo / "README.md").write_text("trusted branch has moved")
    base = commit(repo)
    git(repo, "checkout", "-q", "--detach", common)
    directory = write_submission(repo, common)
    write_submission(repo, common, "submission-b")
    (directory / "score.json").write_bytes(b"{}\r\n")
    head = commit(repo)
    git(repo, "checkout", "-q", "--detach", base)
    assert not directory.exists()
    output = tmp_path / "staged"

    result = subprocess.run(
        (
            sys.executable,
            str(Path(staging.__file__)),
            "--repository",
            str(repo),
            "--base",
            base,
            "--head",
            head,
            "--output",
            str(output),
        ),
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    assert git(repo, "rev-parse", "HEAD") == base
    assert not directory.exists()
    assert {entry.name for entry in output.iterdir()} == {"submission-a", "submission-b"}
    assert (output / "submission-a" / "score.json").read_bytes() == b"{}\r\n"
    for slug in ("submission-a", "submission-b"):
        assert {entry.name for entry in (output / slug).iterdir()} == staging.FILES
        assert json.loads((output / slug / "manifest.json").read_bytes()) == {
            "erasemap_commit": common
        }


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ("unexpected_path", "outside the submission format"),
        ("modified_file", "only regular non-executable files"),
        ("deleted_file", "only regular non-executable files"),
        ("missing_file", "all six protocol files"),
        ("symlink", "only regular non-executable files"),
        ("executable", "only regular non-executable files"),
        ("bad_slug", "outside the submission format"),
        ("invalid_digest", "full tested commit ID"),
        ("too_many", "eight submissions"),
    ],
)
def test_rejects_nonconforming_diff(
    repository: tuple[Path, str], tmp_path: Path, change: str, message: str
) -> None:
    repo, base = repository
    directory = write_submission(repo, base, "Submission-a" if change == "bad_slug" else "a")
    score = directory / "score.json"
    match change:
        case "unexpected_path":
            (directory / "code.py").write_text("# unrelated fixture file\n")
        case "modified_file":
            (repo / "README.md").write_text("changed")
        case "deleted_file":
            (repo / "README.md").unlink()
        case "missing_file":
            score.unlink()
        case "symlink":
            score.unlink()
            score.symlink_to("manifest.json")
        case "executable":
            score.chmod(0o755)
            git(repo, "config", "core.fileMode", "true")
        case "invalid_digest":
            (directory / "manifest.json").write_text('{"erasemap_commit":"HEAD"}')
        case "too_many":
            for index in range(8):
                write_submission(repo, base, f"extra-{index}")
    head = commit(repo)
    output = tmp_path / "staged"

    with pytest.raises(ValueError, match=message):
        staging.stage_external_evidence(repo, base, head, output)
    assert not output.exists()


@pytest.mark.parametrize("limit", ["MAX_FILE_BYTES", "MAX_TOTAL_BYTES"])
def test_rejects_oversized_blobs(
    repository: tuple[Path, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, limit: str
) -> None:
    repo, base = repository
    directory = write_submission(repo, base)
    (directory / "score.json").write_text(" " * 65)
    head = commit(repo)
    monkeypatch.setattr(staging, limit, 64)
    output = tmp_path / "staged"

    with pytest.raises(ValueError, match="size limit"):
        staging.stage_external_evidence(repo, base, head, output)
    assert not output.exists()


def test_rejects_slug_taken_on_the_base(repository: tuple[Path, str], tmp_path: Path) -> None:
    repo, common = repository
    write_submission(repo, common)
    base = commit(repo)
    git(repo, "checkout", "-q", "--detach", common)
    directory = write_submission(repo, common)
    (directory / "score.json").write_text("different submitted score\n")
    head = commit(repo)
    output = tmp_path / "staged"

    with pytest.raises(ValueError, match="only new submission directories"):
        staging.stage_external_evidence(repo, base, head, output)
    assert not output.exists()
