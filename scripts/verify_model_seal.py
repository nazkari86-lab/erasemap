"""Offline signature and arithmetic verification for a recorded checkpoint comparison."""

import argparse
import json
from pathlib import Path

from erasemap.live_label_audit import parse_inputs
from erasemap.live_stores import _load_unique
from erasemap.model_seal import evaluate
from erasemap.proof_bundle import canonical_json, commitment


def verify(raw: bytes, pin: str, inputs: str, nonce: str | None = None) -> str:
    if len(raw) > 32768:
        raise ValueError("File too large")
    data = json.loads(raw, object_pairs_hook=_load_unique)
    xs = parse_inputs(inputs)
    seen = data["observation"]
    result = evaluate(
        data["record"],
        seen,
        pin,
        seen["nonce"] if nonce is None else nonce,
        commitment(xs),
        len(xs),
    )
    if canonical_json(data) != canonical_json(result):
        raise ValueError("Modified report")
    return result["status"]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("report", type=Path)
    p.add_argument("--pin", required=True)
    p.add_argument("--inputs", type=Path, required=True, help="input vectors, one per line")
    p.add_argument("--nonce", help="original challenge, if independently logged")
    args = p.parse_args()
    try:
        with args.report.open("rb") as f, args.inputs.open("r", encoding="utf-8") as xs:
            inputs = xs.read(76001)
            if len(inputs) > 76000:
                raise ValueError("Input too long")
            status = verify(f.read(32769), args.pin, inputs, args.nonce)
    except (ValueError, OSError, TypeError, RecursionError, IndexError, KeyError):
        raise SystemExit("Ошибка проверки подписей или отчёта.") from None
    print("Подписи и сравнение подтверждены.", status)
    if args.nonce is None:
        print("Свежесть ответа по сохранённому файлу не проверена.")


if __name__ == "__main__":
    main()
