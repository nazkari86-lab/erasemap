"""Candidate side only. A reviewer can keep the exhaustive oracle offline."""

import json
import sys
from hashlib import sha256
from pathlib import Path

from erasemap.domains import plan
from erasemap.live_stores import _load_unique


def predict(raw):
    cases = json.loads(raw, object_pairs_hook=_load_unique)
    return dict(cases_sha256=sha256(raw).hexdigest(), plans=[plan(**c) for c in cases])


if __name__ == "__main__":
    print(json.dumps(predict(Path(sys.argv[1]).read_bytes()), separators=(",", ":")))
