"""Synthetic data for the CLI and the browser walkthrough."""

from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path
from shutil import rmtree
from tempfile import mkdtemp

from erasemap.workspace import LocalErasureWorkspace


def seed_demo(workspace: LocalErasureWorkspace) -> int:
    workspace.put("demo-subject", "intake", "Synthetic intake record")
    workspace.put("demo-subject", "preferences", "Synthetic preferences")
    workspace.put("demo-retained", "intake", "Unrelated synthetic intake")
    return workspace.snapshot()


class DashboardExample:
    """A generation inside a directory owned by the demo launcher."""

    def __init__(self, parent: Path) -> None:
        self.directory = Path(mkdtemp(dir=parent))
        try:
            self.database = self.directory / "live.sqlite3"
            self.backup = self.directory / "archive-1.sqlite3"
            self.inventory = self.directory / "expected-archives.json"
            self.workspace = LocalErasureWorkspace.initialize(self.database)
            seed_demo(self.workspace)
            self.workspace.backup(self.backup)
            digest = sha256(self.backup.read_bytes()).hexdigest()
            # The exercise expects a second copy of the same backup. Only the first
            # file is created, so the real inventory checker sees a coverage gap.
            files = [
                {"id": name, "path": name, "sha256": digest}
                for name in ("archive-1.sqlite3", "archive-2.sqlite3")
            ]
            self.inventory.write_text(json.dumps({"backups": files}), encoding="utf-8")
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        rmtree(self.directory, ignore_errors=True)
