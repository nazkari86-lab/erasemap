"""Interactive replay on saved labels, with a widened set of legal continuations."""

from typing import Any

from erasemap.adaptive_labels import Router
from erasemap.label_policy import BUDGETS


def replay(
    clean: list[list[int]],
    proxies: list[list[int]],
    orders: dict[str, list[int]],
    faults: list[list[int]],
    extra: list[list[int]],
    classes: int,
) -> dict[str, Any]:
    modes = {}
    for t, mode in enumerate(("outside", "robust")):
        prefix = orders["shadow3" if t else "shadow"][:2]
        policy = Router(clean, proxies, classes, prefix, t)
        # Keep *exactly the same queries* when widening the permitted menu.
        # Only the stopping and decision rule changes.
        plans = {}
        examples = {}
        for name, rows in (("stale", faults), ("two", extra)):
            keys = []
            for row in rows:
                pair = tuple(row[j] for j in prefix)
                for y in range(classes):
                    key = (y, *pair[1:])
                    plans[",".join(map(str, key))] = policy.route(key)
                keys.append(policy.guarantee(row))
            examples[name] = keys
        modes[mode] = dict(
            prefix=prefix,
            plans=plans,
            minimum=examples,
            counts={str(b): sum(0 < k <= b for k in examples["stale"]) for b in BUDGETS},
        )
    return dict(classes=classes, extra=extra, modes=modes)
