"""Verify an exported scheduler assertion against the pin copied from the original panel."""

import argparse
import json
import re
from hashlib import sha256
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from erasemap.proof_bundle import canonical_json
from erasemap.step_witness import Check, Receipt, verify


def pin_for(public_key: str, request: dict) -> str:
    return sha256(canonical_json([public_key, request])).hexdigest()


def check(raw: bytes, pin: str) -> str:
    def unique(entries):
        if len(dict(entries)) != len(entries):
            raise ValueError("Duplicate key")
        return dict(entries)

    try:
        if len(raw) > 4096 or not re.fullmatch("[0-9a-f]{64}", pin):
            return "UNVERIFIED"
        d = json.loads(raw, object_pairs_hook=unique)
        if not isinstance(d, dict) or set(d) != {
            "public_key",
            "request",
            "signature",
            "response_bit",
        }:
            return "UNVERIFIED"
        if pin_for(d["public_key"], d["request"]) != pin:
            return "UNVERIFIED"
        q = Check(**d["request"])
        key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(d["public_key"]))
        receipt = Receipt(q, d["response_bit"], bytes.fromhex(d["signature"]))
        return verify(q, receipt, key)
    except (TypeError, ValueError, OverflowError, RecursionError):
        return "UNVERIFIED"


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("receipt", type=Path)
    p.add_argument("--pin", required=True, help="64 hex digits copied separately from the panel")
    args = p.parse_args()
    with args.receipt.open("rb") as f:
        status = check(f.read(4097), args.pin)
    print(status)
    raise SystemExit(1 if status == "UNVERIFIED" else 0)
