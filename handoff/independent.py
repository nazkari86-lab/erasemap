"""Run independently supplied archive cases and compare predictions after answer reveal."""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
from datetime import UTC, datetime
from pathlib import Path

from erasemap.backup_inventory import load_backup_inventory
from erasemap.rehearsal import rehearse_inventory

VERDICTS = {"PASS", "FAIL", "UNVERIFIED"}


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def save(path, data):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, indent=2, ensure_ascii=False)
        stream.write("\n")


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def source_id():
    import erasemap

    root = Path(erasemap.__file__).parent
    source = sorted(
        path
        for path in root.rglob("*")
        if path.is_file() and path.suffix in {".py", ".js", ".html", ".css"}
    )
    content = {path.relative_to(root).as_posix(): digest(path) for path in source}
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()


def input_digests(suite_path, suite):
    parent = suite_path.resolve().parent
    fingerprints = {}
    for case in suite["cases"]:
        live = parent / case["live"]
        manifest = parent / case["inventory"]
        files = {"live": digest(live), "inventory": digest(manifest)}
        for extension in ("-wal", "-shm", "-journal"):
            path = Path(str(live) + extension)
            if path.exists():
                raise ValueError("Close the database before freezing files: " + str(path.name))
        for entry in load_backup_inventory(manifest):
            key = f"archive_{entry.input_index}"
            if not entry.path.is_symlink() and entry.path.is_file():
                files[key] = digest(entry.path)
            else:
                files[key] = "MISSING_OR_NOT_REGULAR"
        fingerprints[case["id"]] = files
    return fingerprints


def run(suite_path, commitment, output):
    if len(commitment) != 64 or any(c not in "0123456789abcdef" for c in commitment):
        raise ValueError("Укажи SHA-256 файла ответов.")
    suite_sha = digest(suite_path)
    suite = load(suite_path)
    timestamp = datetime.now(UTC).isoformat()
    cases = suite["cases"]
    case_ids = [case["id"] for case in cases]
    if not cases or len(case_ids) != len(set(case_ids)):
        raise ValueError("Укажи непустой список сценариев. ID должны различаться.")
    frozen_inputs = input_digests(suite_path, suite)
    results = {}
    for case in cases:
        parent = suite_path.resolve().parent
        try:
            report = rehearse_inventory(parent / case["live"], parent / case["inventory"])
        except (ValueError, OSError, RuntimeError) as error:
            results[case["id"]] = {"verdict": "ERROR", "error": str(error)}
        else:
            results[case["id"]] = report
    if digest(suite_path) != suite_sha or input_digests(suite_path, suite) != frozen_inputs:
        raise ValueError("Case files changed during the run.")
    save(
        output,
        {
            "input_sha256": frozen_inputs,
            "suite_sha256": suite_sha,
            "answers_sha256": commitment,
            "implementation_sha256": source_id(),
            "started_utc": timestamp,
            "platform": platform.platform(),
            "python": platform.python_version(),
            "results": results,
        },
    )
    print("Прогнозы сохранены. Зафиксируй SHA-256 до раскрытия ответов:", digest(output))


def score(suite, predictions, frozen_prediction_sha, answers, output):
    if digest(predictions) != frozen_prediction_sha:
        raise ValueError("Prediction file differs from its pre-reveal SHA-256.")
    result = load(predictions)
    revealed = load(answers)
    if not isinstance(revealed.get("nonce"), str) or len(revealed["nonce"]) < 32:
        raise ValueError("Provide a random nonce of at least 32 characters in the answer file.")
    truth = revealed["verdicts"]
    if result["suite_sha256"] != digest(suite) or result["answers_sha256"] != digest(answers):
        raise ValueError("Сценарии или ответы отличаются от зафиксированных.")
    if input_digests(suite, load(suite)) != result["input_sha256"]:
        raise ValueError("Input databases or archives differ from the frozen run.")
    predicted = result["results"]
    ids = {case["id"] for case in load(suite)["cases"]}
    if not isinstance(truth, dict) or set(truth) != ids or set(predicted) != ids:
        raise ValueError("ID сценариев, прогнозов и ответов должны совпадать.")
    if any(label not in VERDICTS for label in truth.values()):
        raise ValueError("Допустимые ответы: PASS, FAIL, UNVERIFIED.")
    rows = [
        {"id": identifier, "expected": expected, "observed": predicted[identifier]["verdict"]}
        for identifier, expected in truth.items()
    ]
    nonpass = [row for row in rows if row["expected"] != "PASS"]
    confusion = {
        expected: {
            observed: sum(
                row["expected"] == expected and row["observed"] == observed for row in rows
            )
            for observed in sorted(VERDICTS | {"ERROR"})
        }
        for expected in sorted(VERDICTS)
    }
    report = {
        "status": "TECHNICAL_RESULT_PENDING_INDEPENDENCE_REVIEW",
        "confusion_matrix": confusion,
        "missed_confirmations": sum(
            count for observed, count in confusion["PASS"].items() if observed != "PASS"
        ),
        "predictions_sha256": digest(predictions),
        "answers_sha256": digest(answers),
        "matched": sum(row["expected"] == row["observed"] for row in rows),
        "total": len(rows),
        "false_pass": sum(row["observed"] == "PASS" for row in nonpass),
        "expected_nonpass": len(nonpass),
        "cases": rows,
    }
    save(output, report)
    print(f"Совпало {report['matched']} из {report['total']}.")
    print(f"Ложных подтверждений: {report['false_pass']}.")


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="action", required=True)
    hash_parser = commands.add_parser("hash")
    hash_parser.add_argument("file", type=Path)
    run_parser = commands.add_parser("run")
    run_parser.add_argument("suite", type=Path)
    run_parser.add_argument("commitment")
    run_parser.add_argument("output", type=Path)
    score_parser = commands.add_parser("score")
    score_parser.add_argument("suite", type=Path)
    score_parser.add_argument("predictions", type=Path)
    score_parser.add_argument("prediction_sha256")
    score_parser.add_argument("answers", type=Path)
    score_parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.action == "hash":
        print(digest(args.file))
    elif args.action == "run":
        run(args.suite, args.commitment, args.output)
    else:
        score(args.suite, args.predictions, args.prediction_sha256, args.answers, args.output)


if __name__ == "__main__":
    main()
