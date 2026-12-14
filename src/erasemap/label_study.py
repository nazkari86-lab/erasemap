"""Paired top-1 tests. Select queries from one reference, never the candidate."""

from __future__ import annotations

import random
from collections.abc import Sequence
from dataclasses import replace
from hashlib import sha256
from math import comb
from typing import Any

from erasemap.adam_study import Adam, AdamStudy, _fit
from erasemap.label_pairs import Brackets, Inputs
from erasemap.neural_state import BATCH, SHARDS, Vector, forward, gradient, split

SCHEMA = "erasemap.labels.v1"
DEPTHS = (0, 4, 8, 12, 16)
BUDGETS = (4, 8, 16, 32)
SELECTION_SEED = 20261214
ARMS = ("reference", "stale", "replay", "other")


class Ensemble:
    def __init__(self, members: tuple[Adam, ...]):
        if len(members) != SHARDS:
            raise ValueError("Missing network")
        self.layers = tuple(split(m.weights) for m in members)

    def scores(self, x: Vector) -> Vector:
        return tuple(
            sum(col) / SHARDS
            for col in zip(*(forward(layer, x)[1] for layer in self.layers), strict=True)
        )

    def __call__(self, xs: Inputs) -> list[int]:
        return [y.index(max(y)) for y in map(self.scores, xs)]


def select_pairs(labels: Sequence[int], order: list[int]) -> list[list[int]]:
    pool = order.copy()
    pairs = []
    for _ in range(max(BUDGETS) // 2):
        if not pool:
            raise ValueError("Insufficient anchors")
        i = pool.pop(0)
        j = next((pos for pos, v in enumerate(pool) if labels[v] != labels[i]), None)
        if j is None:
            raise ValueError("Insufficient class diversity")
        pairs.append([i, pool.pop(j)])
    return pairs


def digest(predictions: Sequence[int]) -> str:
    return sha256(bytes(predictions)).hexdigest()


def uniform(total: int, changed: int, budget: int) -> float:
    if not 0 <= changed <= total or not 0 < budget <= total:
        raise ValueError("Invalid pool")
    return 1 - comb(total - changed, budget) / comb(total, budget)


def step(state: Adam, study: AdamStudy, owner: int, other: bool = False) -> Adam:
    session = 2 if other and study.data.name == "emg" else 1
    batch = study.data.parts[owner, session]
    if other:
        x = batch[:30] if session == 2 else batch[-BATCH:]
    else:
        x = batch[:BATCH]
    return state.advance(gradient(state.weights, x))


def trial(study: AdamStudy, owner: int) -> dict[str, Any]:
    data = study.data
    pos, shard = divmod(data.owners.index(owner), SHARDS)
    route = data.owners[shard::SHARDS]
    kept = route[:pos] + route[pos + 1 :]
    ref = _fit(data, Adam.initial(study.seed, shard), kept)
    initial = study.prefixes[shard, pos].read(study.context(shard, route[:pos]))
    replay = _fit(data, initial, route[pos + 1 :])
    old = study.original[shard]
    stale = replace(ref, first=old.first, second=old.second)
    next_ref = step(ref, study, kept[0])
    next_replay = step(replay, study, kept[0])
    next_stale = step(stale, study, kept[0])
    if replay != ref or next_replay != next_ref or stale.weights != ref.weights:
        raise ValueError("State control failed")

    def network(state: Adam) -> Ensemble:
        return Ensemble((*study.original[:shard], state, *study.original[shard + 1 :]))

    models = {
        k: network(v)
        for k, v in {
            "reference": next_ref,
            "stale": next_stale,
            "replay": next_replay,
            "other": step(ref, study, kept[0], True),
            "pre": ref,
            "pre_stale": stale,
        }.items()
    }
    pool = tuple(x for _, x in data.test)
    clean_scores = [models["reference"].scores(x) for x in pool]
    clean = [v.index(max(v)) for v in clean_scores]
    order = list(range(len(pool)))
    random.Random(SELECTION_SEED).shuffle(order)
    pairs = select_pairs(clean, order)

    def margin(i: int) -> tuple[float, int]:
        a, b, *_ = sorted(clean_scores[i], reverse=True)
        return a - b, i

    top = sorted(range(len(pool)), key=margin)[: max(BUDGETS)]
    indices = [i for pair in pairs for i in pair]
    current = Brackets(
        tuple(pool[i] for i in indices), tuple(clean[i] for i in indices), (0,) * len(pairs)
    )
    segments = []
    for d in range(max(DEPTHS) + 1):
        if d:
            current = current.refine(models["reference"])
        if d in DEPTHS:
            segments.append(current)
    # The candidate and the controls are evaluated only after selection has finished.
    predictions = {name: net(pool) for name, net in models.items() if name != "reference"}
    predictions["reference"] = clean
    if predictions["replay"] != clean or predictions["pre"] != predictions["pre_stale"]:
        raise ValueError("Negative control mismatch")
    changes = {
        name: [i for i, y in enumerate(clean) if y != predictions[name][i]]
        for name in ("stale", "other")
    }
    labels = {}
    starts = {}
    for seg in segments:
        measured = {k: models[k](seg.points) for k in ARMS}
        if measured["reference"] != list(seg.labels) or measured["replay"] != measured["reference"]:
            raise ValueError("Probe control mismatch")
        labels[str(seg.depth)] = {k: measured[k] for k in ("reference", "stale", "other")}
        starts[str(seg.depth)] = list(seg.starts)
    return dict(
        dataset=data.name,
        owner=owner,
        seed=study.seed,
        shard=shard + 1,
        pool=len(pool),
        continued_owner=kept[0],
        digests={k: digest(v) for k, v in predictions.items()},
        changes=changes,
        margin=top,
        pairs=pairs,
        labels=labels,
        starts=starts,
        random=order[: max(BUDGETS)],
        weight_gap=max(
            abs(x - y) for x, y in zip(next_ref.weights, next_stale.weights, strict=True)
        ),
        replay_checks=sum(len(s.points) for s in segments),
    )


def outcome(row: dict[str, Any], d: int, b: int, arm: str) -> dict[str, Any]:
    if d not in DEPTHS or b not in BUDGETS or arm not in ("stale", "other"):
        raise ValueError("Unknown comparison")
    entry = row["labels"][str(d)]
    indexes = [i for i in range(b) if entry[arm][i] != entry["reference"][i]]
    observed = set(row["changes"][arm])
    return dict(
        differences=len(indexes),
        pool_changes=len(observed),
        uniform=uniform(row["pool"], len(observed), b),
        random=len(observed.intersection(row["random"][:b])),
        margin=len(observed.intersection(row["margin"][:b])),
        examples=[
            dict(
                pair=i // 2 + 1,
                side=i % 2,
                reference=entry["reference"][i],
                candidate=entry[arm][i],
                numerator=row["starts"][str(d)][i // 2] + i % 2,
            )
            for i in indexes
        ],
    )


def run_labels(dataset: str, seed: int, owner: int) -> dict[str, Any]:
    row = trial(AdamStudy(dataset, seed), owner)
    return {"schema": SCHEMA, **row}
