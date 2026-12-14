"""A finite continuation policy can rule out consistency, never certify erasure."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from typing import Any

from erasemap.adam_study import Adam, AdamStudy, _fit
from erasemap.label_pairs import Brackets, Label
from erasemap.label_study import Ensemble
from erasemap.neural_state import SHARDS, Samples, gradient

BUDGETS = (4, 8, 16)
DEPTH = 12


def hamming(a: Sequence[Label], b: Sequence[Label]) -> int:
    if not a or len(a) != len(b):
        raise ValueError("Expected equal nonempty signatures")
    return sum(x != y for x, y in zip(a, b, strict=True))


def matches(observed: Sequence[Label], allowed: Sequence[Sequence[Label]]) -> dict[str, int]:
    """Counts matches, reports the best fit and its position. Ties stay visible."""
    distances = [hamming(observed, pattern) for pattern in allowed]
    if not distances:
        raise ValueError("Empty policy")
    best = min(distances)
    return dict(
        minimum=best, first=distances.index(best), ties=distances.count(best), nominal=distances[0]
    )


def policy_trial(study: AdamStudy, row: dict[str, Any]) -> dict[str, Any]:
    data = study.data
    pos, shard = divmod(data.owners.index(row["owner"]), SHARDS)
    route = data.owners[shard::SHARDS]
    kept = route[:pos] + route[pos + 1 :]
    saved = study.prefixes[shard, pos].read(study.context(shard, route[:pos]))
    replay = _fit(data, saved, route[pos + 1 :])
    ref = _fit(data, Adam.initial(study.seed, shard), kept)
    if ref != replay or study.seed != row["seed"] or data.name != row["dataset"]:
        raise ValueError("Policy reference context mismatch")
    old = study.original[shard]
    stale = replace(ref, first=old.first, second=old.second)

    def model(state: Adam) -> Ensemble:
        return Ensemble((*study.original[:shard], state, *study.original[shard + 1 :]))

    batches: list[tuple[int, int, str, Samples]] = []
    for participant in kept:
        for session in (1, 2):
            part = data.parts[participant, session]
            batches.extend(
                (
                    (participant, session, "first", part[:32]),
                    (participant, session, "last", part[-32:]),
                )
            )
            if data.name == "emg" and session == 2:
                batches.append((participant, session, "short", part[:30]))
    batch = batches[0][-1]
    step = ref.advance(gradient(ref.weights, batch))
    nominal = model(step)
    anchors = tuple(data.test[i][1] for pair in row["pairs"][:8] for i in pair)
    seg = Brackets(anchors, tuple(nominal(anchors)), (0,) * 8)
    for _ in range(DEPTH):
        seg = seg.refine(nominal)
    points = seg.points
    if list(seg.starts) != row["starts"][str(DEPTH)][:8]:
        raise ValueError("Changed primary inputs")
    arms = []
    for participant, session, location, x in batches:
        g = gradient(ref.weights, x)
        clean = model(ref.advance(g))(points)
        actual = model(replay.advance(gradient(replay.weights, x)))(points)
        dirty = model(stale.advance(g))(points)
        if actual != clean:
            raise ValueError("Replayed update failed")
        arms.append(
            dict(owner=participant, session=session, position=location, clean=clean, stale=dirty)
        )
    previous = row["labels"][str(DEPTH)]
    if (
        arms[0]["clean"] != previous["reference"][:16]
        or arms[0]["stale"] != previous["stale"][:16]
        or arms[1 if data.name == "har" else 4]["clean"] != previous["other"][:16]
    ):
        raise ValueError("Labels-v1 mismatch")
    prior = model(ref)(points)
    if model(stale)(points) != prior:
        raise ValueError("Pre-step control failed")
    second = model(step.advance(gradient(step.weights, batch)))(points)
    return dict(
        dataset=data.name, owner=row["owner"], seed=study.seed, arms=arms, pre=prior, second=second
    )


def analyze(row: dict[str, Any], budget: int) -> dict[str, Any]:
    if budget not in BUDGETS:
        raise ValueError("Unexpected budget")
    arms = row["arms"]
    patterns = [arm["clean"][:budget] for arm in arms]
    stale = [matches(arm["stale"][:budget], patterns) for arm in arms]
    return dict(
        allowed=len(patterns),
        unique=len(set(map(tuple, patterns))),
        nominal_false_alarms=sum(x != patterns[0] for x in patterns),
        stale_vs_nominal=sum(r["nominal"] > 0 for r in stale),
        stale_outside=sum(r["minimum"] > 0 for r in stale),
        stale_guaranteed_one_error=sum(r["minimum"] > 2 for r in stale),
        primary_outside=stale[0]["minimum"] > 0,
        primary_minimum=stale[0]["minimum"],
        other=matches(arms[1 if row["dataset"] == "har" else 4]["clean"][:budget], patterns),
        second_outside=matches(row["second"][:budget], patterns)["minimum"] > 0,
        closest=min(x["minimum"] for x in stale),
    )
