"""Record numerical execution context, independent of model predictions."""

import hashlib
import os
import platform
import subprocess
from pathlib import Path


def profile(model, features):
    if not isinstance(model, str) or not model.strip():
        raise ValueError("Missing CPU model")
    if not isinstance(features, list) or not features:
        raise ValueError("Missing CPU flags")
    if any(
        not isinstance(k, str) or not k or len(k.split()) != 1 or k != k.strip() for k in features
    ):
        raise ValueError("Each CPU flag must be one token")
    if len(set(features)) != len(features):
        raise ValueError("Repeated CPU flags")
    ordered = sorted(features)
    return dict(
        model=model.strip(),
        flags=ordered,
        sha256=hashlib.sha256(("\n".join(ordered) + "\n").encode()).hexdigest(),
    )


def host():
    system = platform.system()
    if system == "Linux":
        cpu = Path("/proc/cpuinfo").read_text()
        models = set()
        variants = set()
        for line in cpu.splitlines():
            name, _, value = line.partition(":")
            if name.strip() == "model name":
                models.add(value.strip())
            if name.strip() in {"flags", "Features"}:
                variants.add(tuple(sorted(value.split())))
        if len(models) != 1 or len(variants) != 1:
            raise ValueError("No uniform CPU description")
        return profile(models.pop(), list(variants.pop()))
    if system == "Darwin":

        def read(key):
            return subprocess.check_output(
                ["/usr/sbin/sysctl", "-n", key],
                text=True,
                env={"LC_ALL": "C", "PATH": os.defpath},
                timeout=5,
            ).strip()

        model = read("machdep.cpu.brand_string")
        if platform.machine() == "arm64":
            lines = subprocess.check_output(
                ["/usr/sbin/sysctl", "-a"],
                text=True,
                env={"LC_ALL": "C", "PATH": os.defpath},
                timeout=8,
            )
            features = [
                k
                for line in lines.splitlines()
                for k, _, v in [line.partition(":")]
                if k.startswith("hw.optional.") and v.strip() == "1"
            ]
        else:
            features = read("machdep.cpu.features").split()
        return profile(model, features)
    raise ValueError("CPU features not available for this platform")


def differences(first, second):
    for v in (first, second):
        if not isinstance(v, dict):
            raise ValueError("Expected a hardware profile")
        saved = profile(v["model"], v["flags"])
        if not all(v[k] == saved[k] for k in saved):
            raise ValueError("Inconsistent CPU description")
    a = set(first["flags"])
    b = set(second["flags"])
    same = first["model"] == second["model"]
    return dict(
        status="PROFILE_MATCH" if same and a == b else "PROFILE_DIFFERENCE",
        same_model=same,
        only_first=sorted(a - b),
        only_second=sorted(b - a),
        scope="cpu_name_and_visible_flags_only",
    )
