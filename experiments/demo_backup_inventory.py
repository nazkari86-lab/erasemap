"""Show three live decisions on isolated copies of the public Chinook database."""
# ruff: noqa: RUF001 -- This terminal view is written in Russian.

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from run_backup_inventory import PROTOCOL, digest, prepare, run_product

LABELS = {"early": "Ранний", "middle": "Промежуточный", "late": "Поздний"}
VERDICTS = {
    "PASS": "подтверждено",
    "UNVERIFIED": "недостаточно данных",
    "FAIL": "обнаружена ошибка",
}


def show(outcome: dict[str, Any], title: str, display: bool) -> None:
    if display:
        print("\033[2J\033[H", end="")
    print("EraSeMap    Проверка перед восстановлением")
    print("Учебный магазин Chinook  ·  зарегистрированы три архива\n")
    print(title, end="\n\n")
    print(f"{'Архив':<17}{'Проверка':<16}{'Вернулось':>10}{'Сохранено':>12}")
    rows = {item["id"]: item for item in outcome["backups"]}
    for key, label in LABELS.items():
        item = rows[key]
        if item["verdict"] == "PASS":
            data = item["counts"]["stores"]["records"]
            state = "проверен"
            returned, retained = str(data["guarded_target_rows"]), str(data["retained_exact"])
        else:
            state = "нет доступа" if item["reason"] == "unreadable" else "нет проверки"
            returned, retained = "—", "—"
        print(f"{label:<17}{state:<16}{returned:>10}{retained:>12}")
    print(f"\nПроверено архивов   {outcome['verified_backups']} из {outcome['registered_backups']}")
    print("Решение             " + VERDICTS[outcome["verdict"]])
    print("\nВ таблице — счета в основной базе после повтора.")
    print("Программа также сверяет две её зарегистрированные копии.", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--pace", type=float, default=0, help="seconds to read each screen")
    args = parser.parse_args()
    if not 0 <= args.pace <= 60:
        parser.error("--pace must be between 0 and 60 seconds")
    config = json.loads(PROTOCOL.read_text())
    if digest(args.database) != config["database"]["sha256"]:
        parser.error("the demo requires the published Chinook fixture")
    with tempfile.TemporaryDirectory(prefix="erasemap-demo-") as working:
        root = Path(working)
        live, _ = prepare(root, args.database, config["database"]["generations"])
        roster = [
            {"id": k, "path": f"{k}.sqlite", "sha256": digest(root / f"{k}.sqlite")} for k in LABELS
        ]
        manifest = root / "roster.json"
        manifest.write_text(json.dumps({"backups": roster}), encoding="utf-8")
        middle = root / "middle.sqlite"
        private = root / "offline-copy"
        steps = (
            ("Все три архива доступны", None),
            ("Промежуточный архив временно недоступен", (middle, private)),
            ("Архив вернулся. Повторная проверка", (private, middle)),
        )
        for caption, move in steps:
            if move:
                move[0].rename(move[1])
            outcome = run_product(live, manifest)
            show(outcome, caption, sys.stdout.isatty() and args.pace > 0)
            if args.pace:
                time.sleep(args.pace)
            elif not sys.stdout.isatty():
                print()


if __name__ == "__main__":
    main()
