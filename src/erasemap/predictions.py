"""Paired, order-independent classification changes for fixed held-out IDs."""

import csv
import json
from collections import Counter
from pathlib import Path


def read(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f, strict=True)
        if next(reader, None) != ["id", "label", "prediction"]:
            raise ValueError("Expected CSV header id,label,prediction")
        rows = {}
        for row in reader:
            if len(row) != 3 or any(not v.strip() or v != v.strip() for v in row):
                raise ValueError(f"Invalid row at line {reader.line_num}")
            idx, label, pred = row
            if idx in rows:
                raise ValueError(f"Duplicate ID at line {reader.line_num}")
            rows[idx] = (label, pred)
    if not rows:
        raise ValueError("Empty prediction set")
    return rows


def compare(base, current):
    if not base or base.keys() != current.keys():
        raise ValueError("Expected identical nonempty test ID sets")
    n = len(base)
    stats = Counter()
    for idx, (label, old) in base.items():
        target, new = current[idx]
        if label != target:
            raise ValueError("Ground truth changed")
        stats["before"] += int(old == label)
        stats["after"] += int(new == label)
        if old != new:
            stats["corrected" if new == label else "lost" if old == label else "other"] += 1
    return dict(
        n=n,
        before=stats["before"],
        after=stats["after"],
        changed=sum(stats[k] for k in ("corrected", "lost", "other")),
        corrected=stats["corrected"],
        lost=stats["lost"],
        other=stats["other"],
    )


def command(args):
    try:
        result = compare(read(args.before), read(args.after))
    except csv.Error as exc:
        raise ValueError("Invalid CSV") from exc
    if args.explain:
        r = result
        print(f"Правильных ответов до изменения {r['before']} из {r['n']}, после — {r['after']}.")
        print(
            f"Число изменившихся ответов — {r['changed']}. Исправлено ошибок — {r['corrected']}, "
            f"появилось новых — {r['lost']}, другой неверный ответ — {r['other']}."
        )
        print("Проверены только ответы на этих примерах. Для проверки удаления нужен эталон.")
    else:
        print(json.dumps(result))
    return 0
