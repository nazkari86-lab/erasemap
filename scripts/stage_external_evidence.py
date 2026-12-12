from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path

FILES = frozenset(
    {
        "manifest.json",
        "public-package.json",
        "frozen-predictions.json",
        "reveal-key.txt",
        "score.json",
        "attestation.json",
    }
)
COMMIT_ID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
MAX_SUBMISSIONS = 8
MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_TOTAL_BYTES = 32 * 1024 * 1024


def _git(repository: Path, *args: str) -> bytes:
    return subprocess.check_output(
        ("git", "--no-replace-objects", "--literal-pathspecs", "-C", str(repository), *args)
    )


def _require_commit(repository: Path, sha: str) -> None:
    if (
        not COMMIT_ID.fullmatch(sha)
        or _git(repository, "rev-parse", "--verify", f"{sha}^{{commit}}").strip().decode() != sha
    ):
        raise ValueError("base and head must be full commit IDs")


def _submission_changes(repository: Path, merge_base: str, head: str) -> dict[str, dict[str, str]]:
    raw = _git(
        repository,
        "diff",
        "--raw",
        "-z",
        "--no-abbrev",
        "--no-renames",
        "--no-ext-diff",
        "--no-textconv",
        "--ignore-submodules=none",
        merge_base,
        head,
        "--",
    )
    fields = raw.split(b"\0")[:-1]
    if not fields or len(fields) > 2 * MAX_SUBMISSIONS * len(FILES):
        raise ValueError("external evidence PR must add between one and eight submissions")
    submissions: dict[str, dict[str, str]] = {}
    for metadata, raw_path in zip(fields[::2], fields[1::2], strict=True):
        old_mode, mode, _, blob, status = metadata.split()
        if (old_mode, mode, status) != (b":000000", b"100644", b"A"):
            raise ValueError("external evidence PR may add only regular non-executable files")
        parts = raw_path.decode("ascii").split("/")
        if (
            len(parts) != 3
            or parts[0] != "external_results"
            or not SLUG.fullmatch(parts[1])
            or parts[2] not in FILES
        ):
            raise ValueError("external evidence PR contains a path outside the submission format")
        _, slug, filename = parts
        submissions.setdefault(slug, {})[filename] = blob.decode("ascii")
    return submissions


def _submission_blobs(
    repository: Path, submissions: dict[str, dict[str, str]], base: str, merge_base: str
) -> dict[str, dict[str, bytes]]:
    total_bytes = 0
    for slug, files in submissions.items():
        if files.keys() != FILES:
            raise ValueError("each submission must add all six protocol files")
        path = f"external_results/{slug}"
        if any(_git(repository, "ls-tree", "-z", rev, "--", path) for rev in {base, merge_base}):
            raise ValueError("external evidence PR may add only new submission directories")
        for blob in files.values():
            size = int(_git(repository, "cat-file", "-s", blob))
            total_bytes += size
            if size > MAX_FILE_BYTES or total_bytes > MAX_TOTAL_BYTES:
                raise ValueError("external evidence PR exceeds the input size limit")

    packages = {}
    for slug, files in submissions.items():
        package = {name: _git(repository, "cat-file", "blob", blob) for name, blob in files.items()}
        manifest = json.loads(package["manifest.json"])
        tested_commit = manifest.get("erasemap_commit") if isinstance(manifest, dict) else None
        if not isinstance(tested_commit, str) or not COMMIT_ID.fullmatch(tested_commit):
            raise ValueError("submission manifest must name a full tested commit ID")
        packages[slug] = package
    return packages


def stage_external_evidence(repository: Path, base: str, head: str, output: Path) -> None:
    _require_commit(repository, base)
    _require_commit(repository, head)
    merge_bases = _git(repository, "merge-base", "--all", base, head).decode().splitlines()
    if len(merge_bases) != 1:
        raise ValueError("external evidence PR needs a unique merge base")
    merge_base = merge_bases[0]
    submissions = _submission_changes(repository, merge_base, head)
    if len(submissions) > MAX_SUBMISSIONS:
        raise ValueError("external evidence PR may add at most eight submissions")
    packages = _submission_blobs(repository, submissions, base, merge_base)

    output.mkdir()
    for slug, files in packages.items():
        directory = output / slug
        directory.mkdir()
        for name, content in files.items():
            (directory / name).write_bytes(content)


def main() -> int:
    parser = argparse.ArgumentParser(description="Stage data-only evidence from Git commit objects")
    parser.add_argument("--repository", type=Path, default=Path.cwd())
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        stage_external_evidence(args.repository, args.base, args.head, args.output)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"external evidence staging failed: {error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
