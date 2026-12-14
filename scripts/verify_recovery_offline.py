"""Load the packaged Docker images and reproduce the saved recovery comparison."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from contextlib import redirect_stdout
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from scripts.verify_qdrant_recovery import verify as verify_qdrant
from scripts.verify_recovery_receipt import BASELINE, digest, expected_fields, kit_manifest

ARCHITECTURES = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}


def docker_architecture() -> str:
    try:
        os_arch = subprocess.check_output(
            ["docker", "info", "--format", "{{.OSType}}/{{.Architecture}}"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=20,
        ).strip()
    except (OSError, subprocess.SubprocessError) as error:
        raise RuntimeError(
            "Запустите Docker в режиме Linux-контейнеров и повторите команду."
        ) from error
    system, _, raw_arch = os_arch.partition("/")
    arch = ARCHITECTURES.get(raw_arch)
    if system != "linux" or arch is None:
        raise RuntimeError("Для этого пакета нужны Linux-контейнеры Docker на x64 или ARM64.")
    return arch


def image_available(image: str, platform: str) -> bool:
    inspected = subprocess.run(
        ["docker", "image", "inspect", "--platform", platform, "--format", "{{.Id}}", image],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    return inspected.returncode == 0 and inspected.stdout.strip() == image


def load_local_images(images: Path, arch: str) -> tuple[str, str]:
    manifest = json.loads((images / "manifest.json").read_text(encoding="utf-8"))
    entry = manifest[arch]
    archive = images / f"{arch}.tar"
    with archive.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual != entry["archive_sha256"]:
        raise ValueError(f"Контрольная сумма {archive.name} не совпала.")
    platform = f"linux/{arch}"
    qdrant_ids = (entry["qdrant_manifest"], entry["qdrant_config"])
    redis_ids = (entry["redis_manifest"], entry["redis_config"])
    if not all(
        isinstance(image, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", image)
        for image in (*qdrant_ids, *redis_ids)
    ):
        raise ValueError("Некорректный идентификатор локального образа.")

    def resolve(candidates: tuple[str, str]) -> str | None:
        return next((image for image in candidates if image_available(image, platform)), None)

    qdrant, redis = resolve(qdrant_ids), resolve(redis_ids)
    if qdrant is None or redis is None:
        print(f"Загружаем локальные образы Docker для {platform}…", flush=True)
        subprocess.run(["docker", "load", "--input", str(archive)], check=True, timeout=120)
        qdrant, redis = resolve(qdrant_ids), resolve(redis_ids)
    if qdrant is None or redis is None:
        raise RuntimeError(f"После загрузки Docker не видит проверенные образы для {platform}.")
    return qdrant, redis


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Write observations to a new JSON file")
    parser.add_argument("--qdrant-only", action="store_true", help="Run the snapshot checks")
    parser.add_argument("--receipt-stdout", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    try:
        return run_comparison(root, args)
    except (OSError, ValueError, RuntimeError, KeyError, subprocess.SubprocessError) as error:
        print(f"Проверку не удалось завершить. {error}", file=sys.stderr)
        return 1


def run_comparison(root: Path, args: argparse.Namespace) -> int:
    output = sys.stdout
    with redirect_stdout(sys.stderr if args.receipt_stdout else sys.stdout):
        frozen_manifest = kit_manifest(root)
        arch = docker_architecture()
        qdrant_image, redis_image = load_local_images(root / "images", arch)
        if args.qdrant_only:
            from scripts.verify_joint_recovery import verify as verify_joint

            audit = verify_qdrant(qdrant_image, platform=f"linux/{arch}")
            audit["joint"] = verify_joint(root, qdrant_image, f"linux/{arch}")
            if kit_manifest(root) != frozen_manifest:
                raise ValueError("Состав комплекта изменился во время проверки.")
            if audit["erasemap_version"] != frozen_manifest["version"]:
                raise ValueError("Версия запущенной программы отличается от комплекта.")
            audit["source_commit"] = frozen_manifest["commit"]
            data = json.dumps(audit, indent=2)
            if args.output:
                with args.output.open("x", encoding="utf-8") as stream:
                    stream.write(data + "\n")
            else:
                print(data)
            return 0
        result = args.output
        if result is None:
            results_dir = root / "Результаты_прогонов"
            results_dir.mkdir(exist_ok=True)
            timestamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
            result = results_dir / f"Восстановление_{timestamp}_{uuid4().hex[:8]}.json"
        else:
            result = result.resolve()
        receipt = result.with_name(f"{result.stem}.receipt.json")
        if result.exists() or receipt.exists() or not result.parent.is_dir():
            raise ValueError("Укажите новый JSON-файл в существующей папке.")
        print(f"Отчёт прогона будет записан в {result}", flush=True)
        completed = subprocess.run(
            [
                sys.executable,
                "-m",
                "experiments.run_recovery_comparators",
                "--docker-redis",
                "--qdrant-image",
                qdrant_image,
                "--redis-image",
                redis_image,
                "--platform",
                f"linux/{arch}",
                "--expected",
                str(root / BASELINE),
                "--output",
                str(result),
            ],
            cwd=root,
            stdout=sys.stderr if args.receipt_stdout else None,
            check=False,
        )
        if completed.returncode:
            return completed.returncode
        if kit_manifest(root) != frozen_manifest:
            raise ValueError("Манифест изменился во время проверки.")
        fields = expected_fields(root, result, arch)
        with receipt.open("x", encoding="utf-8") as stream:
            json.dump(fields, stream, ensure_ascii=False, indent=2, sort_keys=True)
            stream.write("\n")
        if args.receipt_stdout:
            output.buffer.write(receipt.read_bytes())
        else:
            print(f"Квитанция {receipt}")
            print(f"SHA-256 квитанции {digest(receipt)}")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
