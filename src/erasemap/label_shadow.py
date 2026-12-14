"""Select probes from permitted updates and simulated optimizer faults, then score."""

from __future__ import annotations

from dataclasses import replace
from itertools import product
from typing import Any

from erasemap.adam_study import Adam, AdamStudy, _fit
from erasemap.label_design import assess, choose, plan
from erasemap.label_policy import BUDGETS
from erasemap.label_routes import replay
from erasemap.label_study import Ensemble
from erasemap.neural_state import SHARDS, Samples, gradient
from erasemap.proof_bundle import commitment


def shadow_plan(clean: list[list[int]], shadows: list[list[int]]) -> dict[str, list[int]]:
    if len(shadows) != 3 * len(clean) or not clean:
        raise ValueError("Missing alternatives")
    n = len(clean)
    cuts = []
    for col in zip(*(clean + shadows), strict=True):
        cuts.append(sum(1 << i for i, (x, y) in enumerate(product(col[n:], col[:n])) if x != y))
    reset = [mask & ((1 << (n * n)) - 1) for mask in cuts]
    return {
        name: choose(values, min(len(values), max(BUDGETS)), cap)[0]
        for name, values, cap in (("reset", reset, 1), ("shadow", cuts, 1), ("shadow3", cuts, 3))
    }


def evaluate(
    study: AdamStudy, row: dict[str, Any], ref: dict[str, Any], *, interactive: bool = False
) -> dict[str, Any]:
    name, seed, owner = study.data.name, study.seed, row["owner"]
    if any(r["dataset"] != name or r["owner"] != owner or r["seed"] != seed for r in (row, ref)):
        raise ValueError("Study mismatch")
    shard = study.data.owners.index(owner) % SHARDS
    route = study.data.owners[shard::SHARDS]
    kept = tuple(x for x in route if x != owner)
    state = _fit(study.data, Adam.initial(seed, shard), kept)

    def model(x: Adam) -> Ensemble:
        return Ensemble((*study.original[:shard], x, *study.original[shard + 1 :]))

    # Independently reconstruct the schedules. No stale response is used for selection.
    batches: list[Samples] = []
    for p in kept:
        for session in (1, 2):
            part = study.data.parts[p, session]
            batches.extend((part[:32], part[-32:]))
            if name == "emg" and session == 2:
                batches.append(part[:30])
    gradients = [gradient(state.weights, x) for x in batches]
    allowed = [model(state.advance(g)) for g in gradients]
    anchors = tuple(study.data.test[i][1] for pair in row["pairs"][:4] for i in pair)
    bank, table, orders, n = plan(allowed, anchors)
    extra = _fit(study.data, state, (kept[0],))
    prior = _fit(study.data, Adam.initial(seed, shard), kept[:-1])
    zero = Adam.initial(seed, shard)
    shadow_models: list[Ensemble] = []
    for source in (zero, extra, prior):
        fault = replace(state, first=source.first, second=source.second)
        shadow_models.extend(model(fault.advance(g)) for g in gradients)
    shadows = [m(bank) for m in shadow_models]
    orders.update(shadow_plan(table, shadows))
    # Only now use the real stale response.
    old = study.original[shard]
    stale = replace(state, first=old.first, second=old.second)
    old_models = [model(stale.advance(g)) for g in gradients]
    dirty = [m(bank) for m in old_models]
    legal = [r["clean"] for r in ref["arms"]]
    faults = [r["stale"] for r in ref["arms"]]
    if [v[:8] for v in legal] != [v[:8] for v in table] or [v[:8] for v in faults] != [
        v[:8] for v in dirty
    ]:
        raise ValueError("Bank does not reproduce nominal probes")
    results = {}
    for b in BUDGETS:
        scores = {k: assess(table, dirty, ids[:b]) for k, ids in orders.items()}
        scores["nominal"] = assess(legal, faults, list(range(b)))
        results[str(b)] = scores
    result: dict[str, Any] = dict(
        dataset=name,
        seed=seed,
        owner=owner,
        points=len(bank),
        refined=n,
        plan_inputs=len(allowed) * (8 + len(bank)) + n * 12,
        allowed=len(allowed),
        orders=orders,
        shadow_inputs=len(bank) * len(shadows),
        shadows=shadows,
        clean=table,
        stale=dirty,
        results=results,
        ceiling=assess(table, dirty, list(range(len(bank)))),
    )
    if interactive:
        from erasemap.neighbour_audit import Neighbours

        later = []
        for i, g in enumerate(gradients):
            first = state.advance(g)
            second = first.advance(gradient(first.weights, batches[(i + 1) % len(batches)]))
            later.append(model(second))
        two_steps = [m(bank) for m in later]
        result["neighbours"] = Neighbours.build(
            bank, allowed + later, old_models, shadow_models, orders["shadow"]
        )
        result["probe_digest"] = commitment(bank)
        result["routes"] = replay(table, shadows, orders, dirty, two_steps, 6)
    return result


def live_trial(dataset: str, seed: int, owner: int, *, keep_bank: bool = False) -> dict[str, Any]:
    from erasemap.label_policy import policy_trial
    from erasemap.label_study import SCHEMA, trial

    study = AdamStudy(dataset, seed)
    base = trial(study, owner)
    policy = policy_trial(study, base)
    design = evaluate(study, base, policy, interactive=True)
    if not keep_bank:
        design.pop("shadows")
        design.pop("probe_digest")
        design.pop("neighbours")
    return dict(schema=SCHEMA, base=base, policy=policy, design=design)
