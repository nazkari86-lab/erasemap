"""Replay a signed public draw, the frozen predictions and both independent algorithms."""

import hashlib
import json
import platform
import subprocess
from pathlib import Path

from scripts import blind, heldout_z3

PUBLIC = (
    "868f005eb8e6e4ca0a47c8a77ceaa5309a47978a7c7"
    "1bc5cce96366b5d7a569937c529eeda66c7293784a9402801af31"
)
ROUND = 6731465
D = Path(__file__).resolve().parents[1] / "benchmark/beacon"


def authenticate(pulse, expected=ROUND):
    from py_ecc.bls import G2Basic

    if pulse["round"] != expected:
        raise ValueError("Unexpected draw")
    sig = bytes.fromhex(pulse["signature"])
    msg = hashlib.sha256(
        bytes.fromhex(pulse["previous_signature"]) + expected.to_bytes(8, "big")
    ).digest()
    if pulse["randomness"] != hashlib.sha256(sig).hexdigest() or not G2Basic.Verify(
        bytes.fromhex(PUBLIC), msg, sig
    ):
        raise ValueError("Invalid beacon")
    return pulse["randomness"]


def check():
    def read(name):
        return heldout_z3.read_json(D / (name + ".json"))

    seed = authenticate(read("pulse"))
    cases = heldout_z3.generate(seed)
    raw = (D / "cases.json").read_bytes()
    pred = (D / "predictions.json").read_bytes()
    c, f = (D / "hashes.txt").read_text().split()
    if (
        cases != read("cases")
        or blind.precommit(raw) != (D / "manifest.json").read_bytes()
        or blind.predict(raw, c) != pred
    ):
        raise ValueError("Frozen trial changed")
    first = blind.score(raw, pred, c, f)
    second = heldout_z3.audit(cases, read("predictions"))
    if first != read("enumeration") or json.loads(json.dumps(second)) != read("z3"):
        raise ValueError("Report mismatch")
    for a, b in zip(first["records"], second["records"], strict=True):
        if a["id"] != b["id"] or a["required"] != b["width"] or b["smaller"] != "unsat":
            raise ValueError("Independent algorithms disagree")
    return dict(
        round=ROUND,
        cases=first["cases"],
        verdict=first["verdict"],
        widths=second["widths"],
        python=platform.python_version(),
        solver=subprocess.check_output(["z3", "--version"], text=True).strip(),
    )


if __name__ == "__main__":
    print(json.dumps(check()))
