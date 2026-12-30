"""Compare two saved training reports. Never infer unrestricted erasure from accuracy."""

import json
import re
from pathlib import Path

from erasemap.live_stores import _load_unique


def compare(repair, refit):
    def require(ok, detail):
        if not ok:
            raise ValueError(detail)

    def equal(a, b):
        return json.dumps(a, sort_keys=True, allow_nan=False) == json.dumps(
            b, sort_keys=True, allow_nan=False
        )

    def digest(value):
        require(isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value), "Bad digest")

    observed = {}
    for record, arm in ((repair, "repair"), (refit, "refit")):
        require(isinstance(record, dict) and record["arm"] == arm, "Expected repair and refit")
        common = record["common"]
        require(isinstance(common, dict) and type(record["seed"]) is int, "Invalid run")
        for key in ("init", "schedule", "tokens", "corpus", "code", "protocol"):
            digest(common[key])
        classes = common["names"]
        require(
            isinstance(classes, list)
            and len(classes) > 1
            and all(isinstance(c, str) and c for c in classes)
            and len(set(classes)) == len(classes),
            "Class names",
        )

        def valid(v, c=common, n=classes):
            return (
                isinstance(v, list)
                and len(v) == c["test"]
                and all(type(i) is int and 0 <= i < len(n) for i in v)
            )

        require(type(common["test"]) is int and common["test"] > 0, "No test")
        require(valid(common["labels"]), "Labels")
        train = common["train"]
        drop, more = common["excluded"], common["continuation"]
        require(type(train) is int and train > 1, "Training count")
        for ids in (drop, more):
            require(
                isinstance(ids, list)
                and ids
                and all(type(j) is int and 0 <= j < train for j in ids)
                and len(ids) == len(set(ids)),
                "Expected nonempty, unique training IDs",
            )
        require(set(drop).isdisjoint(more), "Continuation includes excluded training ID")
        for stage in ("checkpoint", "now", "next"):
            state = record[stage]
            require(isinstance(state, dict), "Expected state")
            for key in ("weights", "optimizer"):
                digest(state[key])
            if stage == "checkpoint":
                continue
            digest(state["logits"])
            require(valid(state["pred"]), "Bad predictions")
            previous = observed.setdefault(state["logits"], state["pred"])
            require(previous == state["pred"], "Same logits with inconsistent predictions")
            actual = sum(i == j for i, j in zip(common["labels"], state["pred"], strict=True))
            require(type(state["correct"]) is int and state["correct"] == actual, "Test count")
        require(
            record["now"]["weights"] != record["next"]["weights"]
            and record["now"]["optimizer"] != record["next"]["optimizer"],
            "Missing update",
        )
    require(
        repair["seed"] == refit["seed"] and equal(repair["common"], refit["common"]),
        "Different protocol, inputs, initial state or schedule",
    )
    for field in ("mode", "technical", "experiment"):
        if field in repair or field in refit:
            require(
                field in repair and field in refit and equal(repair[field], refit[field]),
                f"Incompatible {field} metadata",
            )
    gaps = {}
    for stage in ("checkpoint", "now", "next"):
        fields = ["weights", "optimizer"]
        if stage != "checkpoint":
            fields.extend(["logits", "pred"])
        gaps[stage] = [f for f in fields if repair[stage][f] != refit[stage][f]]
    if gaps["checkpoint"]:
        status = "BASELINE_DRIFT"
    elif gaps["now"]:
        status = "REPAIR_MISMATCH"
    elif gaps["next"]:
        status = "RESUME_MISMATCH"
    else:
        status = "MATCH"
    return dict(
        status=status,
        scope="saved_reports_only",
        seed=repair["seed"],
        differences=gaps,
        test=repair["common"]["test"],
        changed_predictions={
            stage: sum(
                i != j for i, j in zip(repair[stage]["pred"], refit[stage]["pred"], strict=True)
            )
            for stage in ("now", "next")
        },
    )


def command(args):
    def read(path):
        return json.loads(Path(path).read_bytes(), object_pairs_hook=_load_unique)

    result = compare(read(args.repair), read(args.refit))
    if getattr(args, "explain", False):
        print(explain(result))
    else:
        print(json.dumps(result))
    return 0 if result["status"] == "MATCH" else 3


def explain(result):
    """Explain comparisons without conflating agreement with physical erasure."""
    status = result["status"]
    change = result["changed_predictions"]
    notes = {
        "BASELINE_DRIFT": "Состояния различались ещё до удаления.",
        "REPAIR_MISMATCH": "После пересчёта состояние отличается от эталона.",
        "RESUME_MISMATCH": "Расхождение появилось после общего дополнительного шага.",
        "MATCH": "Данные отчётов согласуются до и после дополнительного шага.",
    }
    labels = {
        "weights": "веса",
        "optimizer": "память оптимизатора",
        "logits": "оценки классов",
        "pred": "ответы",
    }
    signs = {
        "checkpoint": "При возврате",
        "now": "Сразу после пересчёта",
        "next": "После шага",
    }
    lines = [
        "Совпадение подтверждено в отчётах."
        if status == "MATCH"
        else "Совпадение не подтверждено.",
        notes[status],
        f"Проверено ответов — {result['test']}. "
        f"Различий сразу — {change['now']}, после шага — {change['next']}.",
    ]
    for stage, keys in result["differences"].items():
        if keys:
            lines.append(
                signs[stage]
                + " есть расхождения по полям «"
                + "», «".join(labels[k] for k in keys)
                + "»."
            )
    if not any(change.values()) and status != "MATCH":
        lines.append("Одинаковые ответы скрыли расхождение внутреннего состояния.")
    lines.append(
        "Сравнение отчётов не проверяет физическое удаление и не устанавливает причину различий."
    )
    return "\n".join(lines)
