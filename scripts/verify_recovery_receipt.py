"""Check a portable reproduction report against the released kit."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

SCHEMA = "erasemap-recovery-receipt-v1"
BASELINE = "Результаты_12_испытаний.json"
KIT_MANIFEST = "Манифест_проверки_хранилищ.json"
VERSION = "Версия_проверки.txt"
REQUIRED = {
    "docs/ROW_REPLAY_RU.md",
    "scripts/verify_row_oracle.py",
    "benchmark/results/row-cost-v1.json",
    "benchmark/row-cost-v1.txt",
    "benchmark/catalog-v1.txt",
    "benchmark/results/catalog-v1.json",
    "benchmark/results/catalog-qdrant-v1.json",
    "scripts/verify_mixed_oracle.py",
    "scripts/verify_catalog_qdrant.py",
    "experiments/run_catalog.py",
    "docs/CATALOG_RU.md",
    "docs/catalog-panel.png",
    "benchmark/row-index-v1.txt",
    "benchmark/results/row-index-v1.json",
    "experiments/run_row_index.py",
    "experiments/run_row_cost.py",
    "scripts/verify_basket_torch.py",
    "scripts/build_baskets.py",
    "experiments/run_row_replay.py",
    "benchmark/row-replay-v1.txt",
    "benchmark/results/row-replay-v1.json",
    "benchmark/results/row-torch-v1.json",
    "docs/ADAM_REPAIR_RU.md",
    "benchmark/adam-repair-v1.txt",
    "benchmark/adam-repair-stripes-v1.txt",
    "benchmark/results/adam-repair-v1.json",
    "experiments/run_adam_repair.py",
    "scripts/verify_repair_oracle.py",
    "scripts/verify_model_seal.py",
    "scripts/torch_state_service.py",
    "docs/STEP_BUDGET_RU.md",
    "scripts/verify_selective_budget.py",
    "scripts/verify_step_record.py",
    "scripts/try_step_record.py",
    "experiments/run_step_budget.py",
    "benchmark/step-budget-v1.txt",
    "benchmark/step-budget-v1.json.gz",
    "benchmark/results/step-budget-v1.json",
    "docs/RANK_RU.md",
    "scripts/generate_rank.py",
    "scripts/verify_rank_oracle.py",
    "experiments/run_rank.py",
    "experiments/run_rank_modes.py",
    "benchmark/rank-v1.txt",
    "benchmark/rank-modes-v1.txt",
    "benchmark/results/rank-v1.json",
    "benchmark/results/rank-modes-v1.json",
    BASELINE,
    VERSION,
    "images/manifest.json",
    "run.py",
    "experiments/run_recovery_comparators.py",
    "experiments/run_continuation.py",
    "experiments/run_neural_replay.py",
    "experiments/run_har_placement.py",
    "scripts/verify_har_mlp_torch.py",
    "benchmark/har-mlp-v1.json",
    "benchmark/har-placement-v1.json",
    "benchmark/results/har-placement-v1.json",
    "benchmark/results/har-mlp-v1.json",
    "benchmark/results/har-mlp-torch.json.gz",
    "experiments/run_har_qdrant.py",
    "scripts/prepare_har.py",
    "scripts/verify_har_reference.py",
    "benchmark/continuation-v1.json",
    "benchmark/results/har-svd.json",
    "benchmark/results/har-svd-coefficients.json",
    "benchmark/continuation-stress-v1.json",
    "benchmark/results/continuation-v1.json",
    "benchmark/continuation-basis-v2.json",
    "benchmark/results/continuation-basis-v2.json",
    "experiments/run_continuation_basis.py",
    "scripts/verify_qdrant_recovery.py",
    "scripts/verify_joint_recovery.py",
    "experiments/run_stream.py",
    "experiments/run_resilience.py",
    "experiments/run_catchup.py",
    "experiments/run_restricted.py",
    "experiments/run_adam_margin.py",
    "scripts/verify_margin.py",
    "scripts/verify_margin_torch.py",
    "benchmark/adam-margin-v1.json",
    "benchmark/results/adam-margin-v1.json",
    "scripts/prepare_mhealth.py",
    "scripts/verify_normalized_head.py",
    "scripts/verify_pair_rank.py",
    "scripts/verify_pair_report.py",
    "benchmark/fork-v1.txt",
    "benchmark/fork-transfer-v1.txt",
    "benchmark/results/fork-v1.json",
    "benchmark/results/fork-transfer-v1.json",
    "experiments/run_forks.py",
    "experiments/fork_transfer.py",
    "scripts/verify_fork_inverse.py",
    "scripts/build_chest.py",
    "scripts/verify_fork_report.py",
    "benchmark/total-v1.txt",
    "benchmark/results/total-v1.json",
    "experiments/run_total.py",
    "scripts/verify_total_span.py",
    "docs/TOTAL_RU.md",
    "benchmark/pool-v1.txt",
    "benchmark/pool-amendment-v1.txt",
    "benchmark/pool-controls-v1.txt",
    "benchmark/results/pool-v1.json",
    "benchmark/results/pool-controls-v1.json",
    "scripts/verify_pool_choice.py",
    "experiments/run_pool.py",
    "experiments/pool_controls.py",
    "docs/POOL_RU.md",
    "scripts/verify_reader_frontier.py",
    "experiments/run_reader.py",
    "benchmark/reader-v1.txt",
    "benchmark/reader-extension-v1.txt",
    "benchmark/results/reader-v1.json",
    "docs/READER_RU.md",
    "experiments/pair_minimax.py",
    "experiments/run_pair_models.py",
    "experiments/run_pair_recovery.py",
    "experiments/run_pair_search.py",
    "benchmark/paired-recovery-v1.txt",
    "benchmark/pair-minimax-v1.txt",
    "benchmark/results/paired-recovery-v1.json",
    "benchmark/results/pair-minimax-v1.json",
    "benchmark/results/pair-mhealth-v1.json",
    "benchmark/results/pair-har-v1.json",
    "docs/PAIR_RECOVERY_RU.md",
    "scripts/generate_consensus.py",
    "scripts/generate_consensus_grid.py",
    "scripts/verify_probe_radius.py",
    "experiments/run_consensus.py",
    "experiments/run_consensus_grid.py",
    "benchmark/hand-postures.zip",
    "benchmark/consensus-v1.txt",
    "benchmark/consensus-grid-v1.txt",
    "benchmark/results/consensus-v1.json",
    "benchmark/results/consensus-grid-v1.json",
    "docs/CONSENSUS_RU.md",
    "scripts/verify_gap_witness.py",
    "scripts/verify_gap_report.py",
    "scripts/generate_gap_torch.py",
    "experiments/run_gap.py",
    "scripts/generate_gap_digits.py",
    "experiments/run_gap_transfer.py",
    "benchmark/gap-transfer-v1.txt",
    "benchmark/results/gap-transfer-v1.json",
    "benchmark/gap-v1.txt",
    "benchmark/results/gap-v1.json",
    "benchmark/paired-v1.txt",
    "benchmark/fsdd-v1.0.10.zip",
    "benchmark/results/paired-v1.json",
    "benchmark/results/speaker-torch-v1.json.gz",
    "scripts/generate_speaker_torch.py",
    "scripts/verify_consensus_tree.py",
    "experiments/run_paired.py",
    "benchmark/step-marker-v1.txt",
    "benchmark/spoken-arabic-digit.zip",
    "benchmark/results/step-marker-v1.json",
    "benchmark/results/speech-torch-v1.json.gz",
    "benchmark/results/step-witness-v1.json",
    "scripts/generate_speech_torch.py",
    "scripts/verify_marker_optimum.py",
    "scripts/verify_step_receipt.py",
    "experiments/run_step_marker.py",
    "experiments/verify_step_marker.py",
    "benchmark/optdigits.zip",
    "benchmark/adaptive-labels-v1.txt",
    "benchmark/adaptive-labels-amendment-v1.txt",
    "benchmark/results/adaptive-labels-v1.json",
    "benchmark/results/digits-torch-v1.json.gz",
    "benchmark/results/label-menu-v1.json",
    "scripts/generate_digits_torch.py",
    "scripts/verify_adaptive_paths.py",
    "experiments/run_adaptive_labels.py",
    "experiments/run_har_return.py",
    "experiments/verify_label_routes.py",
    "scripts/verify_label_transfer.py",
    "experiments/run_label_transfer.py",
    "benchmark/labels-transfer-amendment-v1.txt",
    "benchmark/labels-transfer-v1.json",
    "benchmark/results/labels-transfer-v1.json",
    "benchmark/results/labels-transfer-torch-v1.json.gz",
    "scripts/verify_labels_torch.py",
    "benchmark/labels-clarification-v1.txt",
    "benchmark/labels-design-v1.json",
    "benchmark/labels-policy-v1.json",
    "benchmark/labels-shadow-v1.json",
    "benchmark/labels-v1.json",
    "benchmark/results/labels-design-v1.json",
    "benchmark/results/labels-policy-v1.json",
    "benchmark/results/labels-shadow-v1.json",
    "benchmark/results/labels-torch-v1.json.gz",
    "benchmark/results/labels-v1.json",
    "experiments/run_label_design.py",
    "experiments/run_label_policy.py",
    "experiments/run_label_shadow.py",
    "experiments/run_labels.py",
    "experiments/run_adam.py",
    "scripts/verify_adam_torch.py",
    "benchmark/adam-v1.json",
    "benchmark/results/adam-v1.json",
    "benchmark/results/adam-torch-v1.json.gz",
    "experiments/run_missing.py",
    "scripts/verify_missing_blocks.py",
    "scripts/verify_isolation.py",
    "scripts/replay_child.py",
    "images/replay-python.tar",
    "benchmark/missing-v1.json",
    "benchmark/results/missing-v1.json",
    "benchmark/results/isolated-arm64-v1.json",
    "experiments/time_restricted.py",
    "scripts/verify_replay_access.py",
    "benchmark/restricted-v1.json",
    "benchmark/results/restricted-v1.json",
    "benchmark/results/restricted-time-v1.json",
    "experiments/catchup_metrics.py",
    "benchmark/results/catchup-metrics-v1.json",
    "scripts/verify_catchup_cost.py",
    "benchmark/catchup-v1.json",
    "benchmark/results/catchup-v1.json",
    "experiments/resilience_cost.py",
    "experiments/resilience_frequency.py",
    "scripts/verify_stream_layout.py",
    "benchmark/resilience-v1.json",
    "benchmark/results/resilience-v1.json",
    "benchmark/results/resilience-cost-v1.json",
    "benchmark/results/resilience-frequency-v1.json",
    "benchmark/results/stream-layout-v1.json",
    "scripts/verify_stream_torch.py",
    "scripts/prepare_emg.py",
    "src/erasemap/emg_v1.csv.gz",
    "src/erasemap/har_v1.csv.gz",
    "benchmark/stream-v1.json",
    "benchmark/results/stream-torch-v1.json.gz",
    "benchmark/results/stream-v1.json",
    "population/stores.json",
    "population/archives.json",
    "population/population.sqlite",
    "population/recent-copy.sqlite",
    "scripts/verify_recovery_offline.py",
    "scripts/verify_onnx_example.py",
    "examples/onnx/working.onnx",
    "examples/onnx/archive.onnx",
    "examples/onnx/reference.json",
    "scripts/verify_recovery_receipt.py",
}


def package_files(root: Path) -> set[str]:
    wheels = sorted((root / "wheelhouse").glob("erasemap-*.whl"))
    if len(wheels) != 1:
        raise ValueError("Ожидался один пакет EraSeMap.")
    return REQUIRED | {wheels[0].relative_to(root).as_posix()}


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_object(path: Path) -> dict[str, Any]:
    result = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(result, dict):
        raise ValueError(f"Ожидался объект JSON в {path.name}.")
    return result


def kit_manifest(root: Path) -> dict[str, Any]:
    manifest = read_object(root / KIT_MANIFEST)
    files = manifest.get("files")
    package = package_files(root)
    if (
        manifest.keys() != {"files", "commit", "version"}
        or not isinstance(files, dict)
        or files.keys() != package
        or manifest["commit"] != (root / VERSION).read_text(encoding="utf-8").strip()
        or not isinstance(manifest["commit"], str)
        or re.fullmatch(r"[0-9a-f]{40}", manifest["commit"]) is None
        or f"wheelhouse/erasemap-{manifest['version']}-py3-none-any.whl" not in package
    ):
        raise ValueError("Некорректный манифест комплекта.")
    for name, expected in files.items():
        if digest(root / name) != expected:
            raise ValueError(f"Контрольная сумма файла комплекта изменилась. {name}")
    return manifest


def expected_fields(root: Path, result: Path, arch: str) -> dict[str, Any]:
    manifest = kit_manifest(root)
    report = read_object(result)
    baseline = read_object(root / BASELINE)
    images = read_object(root / "images" / "manifest.json")
    if arch not in {"arm64", "amd64"}:
        raise ValueError("Неизвестная архитектура прогона.")
    images = images[arch]
    if report.get("qdrant_image") not in (
        images["qdrant_manifest"],
        images["qdrant_config"],
    ) or report.get("redis_image") not in (images["redis_manifest"], images["redis_config"]):
        raise ValueError("Образы в отчёте отличаются от образов в комплекте.")
    if report.get("era_semap_version") != manifest["version"]:
        raise ValueError("Версия EraSeMap в отчёте отличается от версии комплекта.")
    for field in ("schema_version", "scope", "trials", "totals"):
        # Canonical bytes distinguish JSON false from the number 0.
        if json.dumps(report[field], sort_keys=True) != json.dumps(baseline[field], sort_keys=True):
            raise ValueError(f"Отчёт отличается от эталона в поле {field}.")
    return {
        "schema_version": SCHEMA,
        "kit_manifest_sha256": digest(root / KIT_MANIFEST),
        "source_commit": manifest["commit"],
        "erasemap_version": manifest["version"],
        "platform": f"linux/{arch}",
        "images_archive_sha256": images["archive_sha256"],
        "baseline_sha256": manifest["files"][BASELINE],
        "report_sha256": digest(result),
        "case_count": len(report["trials"]),
    }


def verify_receipt(
    root: Path, result: Path, receipt: Path, *, received_sha256: str | None = None
) -> dict[str, Any]:
    if received_sha256 is not None and digest(receipt) != received_sha256:
        raise ValueError("Квитанция отличается от ранее полученной контрольной суммы.")
    received = read_object(receipt)
    platform = received.get("platform")
    if not isinstance(platform, str) or not platform.startswith("linux/"):
        raise ValueError("Некорректная платформа в квитанции.")
    expected = expected_fields(root, result, platform.split("/", 1)[1])
    if json.dumps(received, sort_keys=True) != json.dumps(expected, sort_keys=True):
        changed = sorted(
            key
            for key in set(received) | set(expected)
            if json.dumps(received.get(key)) != json.dumps(expected.get(key))
        )
        raise ValueError(
            f"Квитанция отличается от прогона или комплекта. Поля {', '.join(changed)}."
        )
    return expected


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--received-sha256")
    args = parser.parse_args()
    try:
        root = Path(__file__).resolve().parents[1]
        verified = verify_receipt(
            root, args.report, args.receipt, received_sha256=args.received_sha256
        )
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"Сверка не пройдена. {error}", file=sys.stderr)
        return 1
    print(f"Квитанция совпала. Сверено {verified['case_count']} случаев.")
    print(f"Версия коммита {verified['source_commit']}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
