"""Prepare a public packet, freeze blind predictions, and score the revealed answers."""

from __future__ import annotations

import argparse
import re
import subprocess
from pathlib import Path
from typing import Any

from external_temporal_challenge.core import canonical_bytes, digest_bytes, read_object
from external_temporal_challenge.runner import current_erasemap_commit, run
from external_temporal_challenge.score import score
from external_temporal_challenge.seal import seal

_PROTOCOL = Path(__file__).with_name("protocol-v1.json")
_FREEZE = "erasemap-temporal-freeze-v1"
_RECEIPT = "erasemap-temporal-prediction-receipt-v1"


def _write(path: Path, data: bytes) -> None:
    with path.open("xb") as stream:
        stream.write(data)


def _hash(path: Path) -> str:
    return digest_bytes(path.read_bytes())


def prepare(authored: Path, directory: Path, commit: str) -> dict[str, Any]:
    if re.fullmatch(r"[0-9a-f]{40}", commit) is None:
        raise ValueError("Enter the agreed 40-character EraSeMap commit.")
    directory.mkdir(parents=True, exist_ok=False)
    private = directory / "private"
    private.mkdir(mode=0o700)
    manifest = seal(authored, private)
    public = directory / "public"
    public.mkdir()
    for name in ("public-cases.json", "commitment-manifest.json"):
        (private / name).rename(public / name)
    frozen = {
        "schema_version": _FREEZE,
        "tested_erasemap_commit": commit,
        "public_cases_sha256": manifest["public_cases_sha256"],
        "manifest_sha256": _hash(public / "commitment-manifest.json"),
        "protocol_sha256": _hash(_PROTOCOL),
    }
    _write(public / "freeze.json", canonical_bytes(frozen))
    return frozen


def _verify_public(public: Path) -> dict[str, Any]:
    frozen = read_object(public / "freeze.json")
    checks = {
        "public_cases_sha256": _hash(public / "public-cases.json"),
        "manifest_sha256": _hash(public / "commitment-manifest.json"),
        "protocol_sha256": _hash(_PROTOCOL),
    }
    if frozen.get("schema_version") != _FREEZE or any(
        frozen.get(k) != v for k, v in checks.items()
    ):
        raise ValueError("Frozen public files or scoring protocol do not match.")
    if (
        read_object(public / "commitment-manifest.json").get("public_cases_sha256")
        != checks["public_cases_sha256"]
    ):
        raise ValueError("The commitment manifest does not match the public cases.")
    if re.fullmatch(r"[0-9a-f]{40}", str(frozen.get("tested_erasemap_commit"))) is None:
        raise ValueError("The freeze does not identify a full EraSeMap revision.")
    return frozen


def predict(public: Path, output: Path) -> dict[str, Any]:
    frozen = _verify_public(public)
    freeze_hash = _hash(public / "freeze.json")
    if frozen["tested_erasemap_commit"] != current_erasemap_commit():
        raise ValueError("The clean EraSeMap checkout does not match the agreed commit.")
    output.mkdir(parents=True, exist_ok=False)
    predictions = output / "predictions.json"
    result = run(public / "public-cases.json", predictions)
    if (
        result["tested_erasemap_commit"] != frozen["tested_erasemap_commit"]
        or result["public_cases_sha256"] != frozen["public_cases_sha256"]
        or _verify_public(public) != frozen
        or _hash(public / "freeze.json") != freeze_hash
    ):
        raise ValueError("Source revision or public cases changed during prediction.")
    receipt = {
        "schema_version": _RECEIPT,
        "freeze_sha256": freeze_hash,
        "predictions_sha256": _hash(predictions),
        "prediction_count": len(result["predictions"]),
        "tested_erasemap_commit": result["tested_erasemap_commit"],
    }
    _write(output / "receipt.json", canonical_bytes(receipt))
    return receipt


def grade(
    public: Path, predictions: Path, receipt: Path, answers: Path, output: Path
) -> dict[str, Any]:
    frozen = _verify_public(public)
    received = read_object(receipt)
    predictions_hash = _hash(predictions)
    if (
        received.get("schema_version") != _RECEIPT
        or received.get("freeze_sha256") != _hash(public / "freeze.json")
        or received.get("predictions_sha256") != predictions_hash
        or received.get("tested_erasemap_commit") != frozen["tested_erasemap_commit"]
    ):
        raise ValueError("Predictions or pre-reveal receipt do not match the frozen challenge.")
    report = score(
        public / "public-cases.json",
        predictions,
        answers,
        public / "commitment-manifest.json",
        _PROTOCOL,
        predictions_sha256=predictions_hash,
    )
    if report["tested_erasemap_commit"] != frozen["tested_erasemap_commit"] or report["metrics"][
        "case_count"
    ] != received.get("prediction_count"):
        raise ValueError("Prediction metadata does not match the agreed challenge.")
    report["freeze_sha256"] = received["freeze_sha256"]
    report["receipt_sha256"] = _hash(receipt)
    _write(output, canonical_bytes(report))
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    author = commands.add_parser("prepare", help="separate public files from private answers")
    author.add_argument("authored", type=Path)
    author.add_argument("directory", type=Path)
    author.add_argument("--commit", required=True)
    run_blind = commands.add_parser(
        "predict", help="make predictions and a receipt on a clean checkout"
    )
    run_blind.add_argument("public", type=Path)
    run_blind.add_argument("output", type=Path)
    evaluator = commands.add_parser("grade", help="score against the evaluator-held receipt")
    evaluator.add_argument("public", type=Path)
    evaluator.add_argument("predictions", type=Path)
    evaluator.add_argument("receipt", type=Path)
    evaluator.add_argument("answers", type=Path)
    evaluator.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        if args.action == "prepare":
            report = prepare(args.authored, args.directory, args.commit)
        elif args.action == "predict":
            report = predict(args.public, args.output)
        else:
            report = grade(args.public, args.predictions, args.receipt, args.answers, args.output)
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        parser.exit(2, f"Temporal evaluation error: {error}\n")
    print(canonical_bytes(report).decode(), end="")
    return int(args.action == "grade" and not report["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
