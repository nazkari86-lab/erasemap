"""Offline replay of the bundled evidence, using the standard library only."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECKS = (
    ("Удаление и повторное обучение на UCI HAR", "-m", "scripts.check_offline"),
    ("Модели и векторное хранилище", "-m", "scripts.check_large"),
    ("Сохранённые ответы на 77 темах", "-m", "scripts.verify77"),
    ("Отчёт по каждой теме", "-m", "scripts.topics77"),
    ("Промежуточные результаты поиска", "-m", "scripts.check_transition77"),
    ("Чтение для новых запросов", "-m", "scripts.check_reads"),
    ("Сохранённые измерения времени", "-m", "scripts.check_latency"),
    ("Чтение записей SQLite", "-m", "experiments.read_store"),
    ("Контрольный набор поиска", "-m", "scripts.check_replication"),
    ("52 серии поиска", "-m", "scripts.check_replication", "--series"),
    (
        "720 задач размещения копий",
        "scripts/domain_review.py",
        "archive",
        "benchmark/domains/review",
    ),
)


def run(checks=CHECKS):
    if sys.version_info < (3, 11):  # noqa: UP036 - launched without an installer
        print("Требуется Python 3.11 или новее.")
        return 1
    env = dict(os.environ, PYTHONPATH=os.pathsep.join((str(ROOT / "src"), str(ROOT))))
    for name in ("PYTHONOPTIMIZE", "PYTHONHOME", "PYTHONSAFEPATH"):
        env.pop(name, None)
    print("Сверка результатов из комплекта EraSeMap без сети.")
    failures = 0
    for i, (title, *args) in enumerate(checks, 1):
        print(f"[{i:02}/{len(checks)}] {title}", end=" … ", flush=True)
        try:
            result = subprocess.run(
                [sys.executable, "-X", "utf8", "-B", "-S", *args],
                cwd=ROOT,
                env=env,
                capture_output=True,
                timeout=300,
            )
        except subprocess.TimeoutExpired:
            print("превышено время проверки")
        except OSError as error:
            print(f"не удалось запустить ({error})")
        else:
            if result.returncode == 0:
                print("пройдено")
                continue
            print("ошибка")
            detail = (result.stderr or result.stdout).decode("utf-8", errors="replace").strip()
            print(detail[-600:] or f"Код завершения {result.returncode}")
        print("Модуль проверки", *args)
        failures += 1
    print(f"\nПройдено {len(checks) - failures} из {len(checks)} проверок.")
    if failures or not checks:
        print("Сверка не завершена. Проверьте сообщения выше и целостность комплекта.")
        return 1
    print("Сохранённые результаты согласуются с проверками.")
    print("Большие модели заново не обучались. Ваши хранилища не проверялись.")
    return 0


if __name__ == "__main__":
    sys.exit(run())
