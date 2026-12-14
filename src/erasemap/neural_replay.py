"""Deletion replay for participant-sharded training. Never mutates user stores."""

from __future__ import annotations

import json
from dataclasses import dataclass
from hashlib import sha256
from typing import Any

from erasemap.continuation import ATOL, INPUT_DIGEST, TRAIN, Cohort, differences, schedule
from erasemap.neural_state import (
    SCHEMA,
    SHARDS,
    SIZE,
    Network,
    Samples,
    Scores,
    Vector,
    check_fork,
    classify,
    distance,
    samples,
    steps,
)
from erasemap.proof_bundle import canonical_json, commitment

ASSIGNMENT = tuple(TRAIN[s::SHARDS] for s in range(SHARDS))
Ensemble = tuple[Network, ...]


@dataclass(frozen=True)
class Archive:
    """An offline store and a separate trusted digest inventory for this experiment."""

    entries: dict[tuple[int, int], bytes]
    inventory: dict[tuple[int, int], str]

    @classmethod
    def build(cls, seed: int, records: dict[int, Samples]) -> Archive:
        entries = {}
        for shard, people in enumerate(ASSIGNMENT):
            state = Network.initialize(seed, shard)
            for i, owner in enumerate(people, 1):
                state = state.learn(records[owner])
                entries[shard, i] = canonical_json(
                    [SCHEMA, INPUT_DIGEST, seed, shard, people[:i], state.weights, state.velocity]
                )
        return cls(entries, {k: sha256(v).hexdigest() for k, v in entries.items()})

    def read(self, seed: int, shard: int, position: int) -> Network | None:
        key = shard, position
        blob = self.entries.get(key)
        if not blob or self.inventory.get(key) != sha256(blob).hexdigest():
            return None
        try:
            fields = json.loads(blob)
        except (ValueError, RecursionError):
            return None
        if (
            not isinstance(fields, list)
            or len(fields) != 7
            or fields[:-2]
            != [SCHEMA, INPUT_DIGEST, seed, shard, list(ASSIGNMENT[shard][:position])]
        ):
            return None
        try:
            return Network(tuple(fields[-2]), tuple(fields[-1]))
        except (TypeError, ValueError):
            return None


def recover(
    seed: int, retained: dict[int, Samples], archive: Archive
) -> tuple[Ensemble, list[dict[str, int]]]:
    """Only states before the first erased owner are eligible, including after fallback."""
    result = []
    paths = []
    for shard, owners in enumerate(ASSIGNMENT):
        first = next((i for i, p in enumerate(owners) if p not in retained), len(owners))
        state = None
        reused = first
        while reused:
            state = archive.read(seed, shard, reused)
            if state is not None:
                break
            reused -= 1
        if state is None:
            state = Network.initialize(seed, shard)
        work = 0
        for person in owners[reused:]:
            if person in retained:
                state = state.learn(retained[person])
                work += steps(len(retained[person]))
        paths.append(
            dict(
                shard=shard,
                retained_prefix=reused,
                invalidated=len(owners) - first,
                fallbacks=first - reused,
                steps=work,
            )
        )
        result.append(state)
    return tuple(result), paths


def fresh(seed: int, records: dict[int, Samples]) -> Ensemble:
    states = []
    for shard, owners in enumerate(ASSIGNMENT):
        state = Network.initialize(seed, shard)
        for owner in owners:
            if owner in records:
                state = state.learn(records[owner])
        states.append(state)
    return tuple(states)


def progression(initial: Ensemble, data: Samples) -> Ensemble:
    return (initial[0].learn(data), *initial[1:])


def inspect_state(clean: Ensemble, suspect: Ensemble, selected: tuple[int, ...]) -> dict[str, Any]:
    """Diagnostic is performed on independent copies. No missing step can produce a pass."""
    if (
        len(clean) != SHARDS
        or len(suspect) != SHARDS
        or len(set(selected)) != len(selected)
        or any(type(i) is not int or i not in range(SHARDS) for i in selected)
    ):
        raise ValueError("Invalid shard selection")
    changed = []
    for i in selected:
        before = distance(clean[i].weights, suspect[i].weights)
        drift = check_fork(clean[i], suspect[i])
        if before > ATOL or drift > ATOL:
            changed.append(i)
    status = (
        "DIFFERENT"
        if changed
        else ("MATCH_WITHIN_TEST" if len(selected) == SHARDS else "UNVERIFIED")
    )
    return dict(status=status, changed=changed, checked=list(selected))


def delta(clean: Ensemble, suspect: Ensemble) -> dict[str, float]:
    pairs = list(zip(clean, suspect, strict=True))
    return dict(
        weights=max(distance(a.weights, b.weights) for a, b in pairs),
        velocity=max(distance(a.velocity, b.velocity) for a, b in pairs),
    )


class NeuralStudy:
    def __init__(self, seed: int, cohort: Cohort | None = None) -> None:
        data = cohort or Cohort.load()
        self.seed = seed
        self.people = {p: samples(data.people[p]) for p in TRAIN}
        self.test = samples(data.test)
        self.truth = tuple(y for y, _ in self.test)
        self.update = samples(data.update)
        self.archive = Archive.build(seed, self.people)
        self.original, _ = recover(seed, self.people, self.archive)
        self.cache: dict[Vector, Scores] = {}

    def labels(self, models: Ensemble) -> tuple[int, ...]:
        scores = []
        for m in models:
            if m.weights not in self.cache:
                if len(self.cache) >= 40:
                    self.cache.pop(next(iter(self.cache)))
                self.cache[m.weights] = m.predict(self.test)
            scores.append(self.cache[m.weights])
        return classify(tuple(scores))

    def correct(self, labels: tuple[int, ...]) -> int:
        return len(self.truth) - differences(labels, self.truth)

    def run(
        self,
        start: int,
        length: int,
        *,
        reference: dict[str, Any] | None = None,
        recovered: dict[int, Samples] | None = None,
    ) -> dict[str, Any]:
        deleted = schedule(start, length)
        kept = {p: rows for p, rows in self.people.items() if p not in deleted}
        if recovered is not None:
            if recovered != kept:
                raise ValueError("Recovered rows differ in ownership, order or contents")
            kept = recovered
        clean = fresh(self.seed, kept)
        reloaded, trace = recover(self.seed, kept, self.archive)
        steps_full = sum(steps(len(rows)) for rows in kept.values())
        retrained = sum(row["steps"] for row in trace)
        entire_shards = sum(
            steps(len(kept[p]))
            for people in ASSIGNMENT
            if set(people).intersection(deleted)
            for p in people
            if p in kept
        )
        clean_predictions = self.labels(clean)
        expected = progression(clean, self.update)
        future_predictions = self.labels(expected)
        all_shards = tuple(range(SHARDS))
        cases = {
            "stale": tuple(
                Network(new.weights, old.velocity)
                for new, old in zip(clean, self.original, strict=True)
            ),
            "reset": tuple(Network(new.weights, (0.0,) * SIZE) for new in clean),
            "replay": reloaded,
        }
        rows: dict[str, Any] = {}
        if reference is not None:
            reference.update(seed=self.seed, owner=start)
            reference["clean"] = self.reference(clean, clean_predictions)
            reference["future"] = self.reference(expected[:1], future_predictions)
        for name, states in cases.items():
            current = self.labels(states)
            updated = progression(states, self.update)
            labels = self.labels(updated)
            now_delta = delta(clean, states)
            next_delta = delta(expected, updated)
            checked = inspect_state(clean, states, all_shards)
            partial = inspect_state(clean, states, (0,))
            changed = differences(labels, future_predictions)
            exact = clean == states and expected == updated
            rows[name] = dict(
                now=differences(current, clean_predictions),
                after=changed,
                correct=self.correct(labels),
                state_gap=now_delta,
                future_gap=next_delta,
                exact=exact,
                all_probes=checked,
                single_probe=partial,
                status="DIFFERENT" if not exact else checked["status"],
            )
            if reference is not None and name != "replay":
                reference[name] = dict(**self.reference(updated[:1], labels), changed=changed)
        baseline = self.labels(self.original)
        return dict(
            schema=SCHEMA,
            seed=self.seed,
            deleted=list(deleted),
            dataset=INPUT_DIGEST,
            training_rows=sum(len(r) for r in kept.values()),
            test_rows=len(self.truth),
            update_rows=len(self.update),
            update_shard=0,
            before_correct=self.correct(baseline),
            initial_changes=differences(baseline, clean_predictions),
            clean_correct=self.correct(clean_predictions),
            future_correct=self.correct(future_predictions),
            work=dict(full=steps_full, affected=entire_shards, replay=retrained),
            trace=trace,
            results=rows,
            labels_digest=commitment([clean_predictions, future_predictions]),
        )

    def reference(self, states: Ensemble, predictions: tuple[int, ...]) -> dict[str, Any]:
        return dict(
            weights=[v for m in states for v in m.weights],
            velocity=[v for m in states for v in m.velocity],
            correct=self.correct(predictions),
        )
