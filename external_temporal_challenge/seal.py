from __future__ import annotations

import argparse
import secrets
from pathlib import Path

from erasemap.temporal import RSEVerdict
from external_temporal_challenge.core import (
    ANSWERS_SCHEMA,
    MANIFEST_SCHEMA,
    PUBLIC_SCHEMA,
    SUITE_SCHEMA,
    canonical_bytes,
    digest_bytes,
    read_object,
    valid_cost,
    validate_public_suite,
)


def seal(authored_path: Path, output: Path) -> dict[str, object]:
    authored = read_object(authored_path)
    if authored.get("schema_version") != SUITE_SCHEMA:
        raise ValueError("unsupported authored temporal suite schema")
    if set(authored) != {"schema_version", "author", "cases"}:
        raise ValueError("authored temporal suite fields do not match schema")
    if not isinstance(authored["cases"], list):
        raise ValueError("authored temporal cases must be an array")
    public_cases = []
    answers = []
    for item in authored["cases"]:
        if not isinstance(item, dict) or "expected" not in item:
            raise ValueError("every authored case requires expected labels")
        expected = item["expected"]
        if not isinstance(expected, dict) or set(expected) != {"verdict", "minimum_cost"}:
            raise ValueError("invalid authored expected labels")
        if not isinstance(expected["verdict"], str) or expected["verdict"] not in {
            verdict.value for verdict in RSEVerdict if verdict is not RSEVerdict.STATE_LIMIT
        }:
            raise ValueError("unknown authored temporal verdict")
        if expected["minimum_cost"] is not None and not valid_cost(expected["minimum_cost"]):
            raise ValueError("authored minimum_cost must be null or a nonnegative integer")
        public_cases.append({key: value for key, value in item.items() if key != "expected"})
        answers.append(
            {
                "case_id": item.get("case_id"),
                "verdict": expected["verdict"],
                "minimum_cost": expected["minimum_cost"],
            }
        )
    public = {"schema_version": PUBLIC_SCHEMA, "author": authored["author"], "cases": public_cases}
    validate_public_suite(public)
    answer_payload = {
        "schema_version": ANSWERS_SCHEMA,
        "nonce": secrets.token_hex(32),
        "answers": answers,
    }
    public_bytes = canonical_bytes(public)
    answer_bytes = canonical_bytes(answer_payload)
    manifest = {
        "schema_version": MANIFEST_SCHEMA,
        "public_cases_sha256": digest_bytes(public_bytes),
        "answers_sha256": digest_bytes(answer_bytes),
        "case_count": len(public_cases),
    }
    output.mkdir(parents=True, exist_ok=True)
    artifacts = {
        "public-cases.json": public_bytes,
        "answers.private.json": answer_bytes,
        "commitment-manifest.json": canonical_bytes(manifest),
    }
    for name in artifacts:
        if (output / name).exists():
            raise FileExistsError(output / name)
    for name, data in artifacts.items():
        with (output / name).open("xb") as stream:
            stream.write(data)
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("authored_suite", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(canonical_bytes(seal(args.authored_suite, args.output)).decode(), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
