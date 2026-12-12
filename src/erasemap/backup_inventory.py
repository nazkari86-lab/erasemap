"""Strict parsing for operator-supplied backup inventory manifests."""

from __future__ import annotations

import json
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_MAX_MANIFEST_BYTES = 4 * 1024 * 1024


@dataclass(frozen=True)
class BackupEntry:
    identifier: str
    identifier_valid: bool
    path: Path
    sha256: str
    input_index: int
    invalid_reason: str | None = None


def load_backup_inventory(manifest_path: Path) -> list[BackupEntry]:
    """Load a nonempty JSON inventory, retaining invalid rows as coverage gaps."""
    try:
        info = manifest_path.lstat()
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("inventory manifest must be a regular file")
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(manifest_path, flags), "rb") as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino) != (
                info.st_dev,
                info.st_ino,
            ):
                raise ValueError("inventory manifest changed while opening")
            raw = stream.read(_MAX_MANIFEST_BYTES + 1)
            after = os.fstat(stream.fileno())
            if (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns) != (
                opened.st_dev,
                opened.st_ino,
                opened.st_size,
                opened.st_mtime_ns,
            ):
                raise ValueError("inventory manifest changed while reading")
    except OSError:
        raise ValueError("inventory manifest is unreadable") from None
    if len(raw) > _MAX_MANIFEST_BYTES:
        raise ValueError("inventory manifest is too large")
    try:
        document: Any = json.loads(raw, object_pairs_hook=_unique_object)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        raise ValueError("inventory manifest is invalid JSON or contains duplicate keys") from None
    if not isinstance(document, dict) or set(document) != {"backups"}:
        raise ValueError("inventory manifest must contain only a backups array")
    rows = document["backups"]
    if not isinstance(rows, list) or not rows:
        raise ValueError("inventory backups must be a nonempty array")

    entries: list[BackupEntry] = []
    for index, row in enumerate(rows):
        reason: str | None = None
        identifier = f"invalid-{index + 1}"
        identifier_valid = False
        path = manifest_path.parent / f"invalid-{index + 1}"
        digest = ""
        if not isinstance(row, dict) or set(row) != {"id", "path", "sha256"}:
            reason = "invalid_entry"
        else:
            raw_id, raw_path, raw_digest = row["id"], row["path"], row["sha256"]
            if not _safe_identifier(raw_id):
                reason = "invalid_id"
            else:
                identifier = raw_id
                identifier_valid = True
            if (
                not isinstance(raw_path, str)
                or not raw_path
                or "\x00" in raw_path
                or Path(raw_path).is_absolute()
            ):
                reason = reason or "invalid_path"
            else:
                path = manifest_path.parent / raw_path
            if not isinstance(raw_digest, str) or re.fullmatch(r"[0-9a-f]{64}", raw_digest) is None:
                reason = reason or "invalid_digest"
            else:
                digest = raw_digest
        entries.append(BackupEntry(identifier, identifier_valid, path, digest, index, reason))
    return entries


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON object key")
        result[key] = value
    return result


def _safe_identifier(value: Any) -> bool:
    if not isinstance(value, str) or not value or len(value) > 128 or value != value.strip():
        return False
    if value in {".", ".."}:
        return False
    return all(character.isalnum() or character in " ._-" for character in value)
