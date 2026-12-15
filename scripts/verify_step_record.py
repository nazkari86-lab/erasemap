"""Recompute a downloaded comparison and verify the separate trainer event."""

import argparse
import json
from pathlib import Path

from erasemap.live_stores import _load_unique
from erasemap.step_record import REPORT, reviewed
from scripts.verify_gap_report import canonical, check_rank


def verify(raw, pin):
    if len(raw) > 262144:
        raise ValueError("File too large")
    obj = json.loads(raw, object_pairs_hook=_load_unique)
    if type(obj) is not dict or obj.get("schema") != REPORT:
        raise ValueError("Incorrect report")
    check_rank(obj["before"])
    expected = reviewed(obj["before"], pin, json.dumps(obj["record"]))
    if canonical(expected) != canonical(obj):
        raise ValueError("Result differs")
    return expected["status"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("report", type=Path)
    parser.add_argument("--pin", required=True, help="independent trainer pin")
    args = parser.parse_args()
    try:
        with args.report.open("rb") as f:
            value = verify(f.read(262145), args.pin)
    except (ValueError, RecursionError, TypeError, KeyError, OSError, IndexError):
        raise SystemExit("Ошибка проверки записи или расчёта.") from None
    print("Подпись события верна. Расчёт совпал.", value)
    print("Подпись не подтверждает подлинность самих ответов и контрольных запусков.")


if __name__ == "__main__":
    main()
