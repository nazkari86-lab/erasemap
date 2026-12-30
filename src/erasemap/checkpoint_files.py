"""Stream a verified checkpoint to a new file. Never deserialize user artifacts."""

import hashlib
import json
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from erasemap import domains
from erasemap.live_stores import _load_unique


def restore(root, output, cutoff, manifest):
    """Trusted immutable local root, trusted manifest for one run and clean cutoff.

    Refuse symlinks escaping the root. Use a sibling temporary file followed
    by a no-clobber link. A failed attempt must never publish partial bytes.
    """
    if type(cutoff) is not int or cutoff < 0:
        raise ValueError("A nonnegative safe cutoff is required")
    keys = {"zones", "host_failures", "zone_failures", "servers", "sha256"}
    if not isinstance(manifest, dict) or set(manifest) != keys:
        raise ValueError("Expected zones, host_failures, zone_failures, servers and sha256")
    info = manifest["sha256"]
    if not isinstance(info, dict) or not all(
        isinstance(k, str)
        and re.fullmatch("[1-9][0-9]*", k)
        and isinstance(v, str)
        and re.fullmatch("[0-9a-f]{64}", v)
        for k, v in info.items()
    ):
        raise ValueError("Expected a mapping of checkpoint numbers to SHA-256 digests")
    layout = manifest["servers"]
    domains.compress(
        layout, manifest["zones"], manifest["zone_failures"], manifest["host_failures"]
    )
    base = Path(root).resolve(strict=True)
    dest = Path(output)
    if not base.is_dir() or os.path.lexists(dest):
        raise ValueError("Expected a checkpoint directory and a new output path")
    choices = sorted(
        (-t, z, h)
        for z, zone in enumerate(layout)
        for h, points in enumerate(zone)
        for t in points
        if t <= cutoff
    )
    rejected = []
    with TemporaryDirectory(dir=dest.parent) as work:
        tmp = Path(work) / "verified"
        for neg, z, h in choices:
            step = str(-neg)
            key = f"{z}/{h}/{step}"
            if step not in info:
                rejected.append([key, "missing_digest"])
                continue
            src = base / key
            if (
                any(x.is_symlink() for x in [src, src.parent, src.parent.parent])
                or not src.is_file()
            ):
                rejected.append([key, "unavailable"])
                continue
            try:
                with src.open("rb") as stream, tmp.open("wb") as out:
                    digest = hashlib.sha256()
                    while chunk := stream.read(1024 * 1024):
                        digest.update(chunk)
                        out.write(chunk)
            except OSError:
                rejected.append([key, "io_error"])
                continue
            if digest.hexdigest() != info[step]:
                rejected.append([key, "digest_mismatch"])
                continue
            os.link(tmp, dest)
            return dict(
                status="VERIFIED_COPY", step=-neg, source=key, sha256=info[step], rejected=rejected
            )
    return dict(status="RETRAIN", step=0, rejected=rejected)


def command(args):
    import sys

    data = json.load(sys.stdin, object_pairs_hook=_load_unique)
    result = restore(args.root, args.output, args.cutoff, data)
    print(json.dumps(result))
    return 0 if result["status"] == "VERIFIED_COPY" else 3
