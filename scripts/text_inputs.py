"""Explicit opt-in dataset and model download. Only hash-pinned passive data files."""

import argparse
import hashlib
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

CACHE = Path.home() / ".cache/erasemap/open09"
MANIFEST = Path(__file__).resolve().parents[1] / "benchmark/text_inputs.json"


def validate(path, meta):
    with path.open("rb") as f:
        if (
            path.stat().st_size != meta["size"]
            or hashlib.file_digest(f, "sha256").hexdigest() != meta["sha256"]
        ):
            raise ValueError(f"Input checksum mismatch: {path.name}")


def sources(root, download=False):
    for name, meta in json.loads(MANIFEST.read_text()).items():
        path = root / name
        if download and not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=path.parent, delete=False) as dst:
                tmp = Path(dst.name)
            try:
                with urlopen(meta["url"], timeout=150) as resp, tmp.open("wb") as f:
                    f.write(resp.read(meta["size"] + 1))
                validate(tmp, meta)
                tmp.replace(path)
            finally:
                tmp.unlink(missing_ok=True)
        if not path.exists():
            raise ValueError(f"Missing {name}. Run python -m scripts.text_inputs --download")
        validate(path, meta)
    return hashlib.sha256(MANIFEST.read_bytes()).hexdigest()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--cache", type=Path, default=CACHE)
    p.add_argument("--download", action="store_true")
    a = p.parse_args()
    print(sources(a.cache, a.download))
