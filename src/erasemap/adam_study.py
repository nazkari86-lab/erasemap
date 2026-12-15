"""Exact replay and paired step diagnostics on the two bundled public fixtures."""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from hashlib import sha256
from math import isfinite, sqrt
from typing import Any

from erasemap.continuation import ATOL, differences
from erasemap.neural_state import (
    BATCH,
    PASSES,
    SEEDS,
    SHARDS,
    SIZE,
    Network,
    Samples,
    Vector,
    classify,
    distance,
    gradient,
)
from erasemap.stream_data import Data, load_data

SCHEMA = "erasemap.adam.v1"
BETA1, BETA2, RATE, EPS = 0.9, 0.999, 0.001, 1e-8
PROBE = 0.01
ZERO = (0.0,) * SIZE


def denominator(value: float, correction: float) -> float:
    return sqrt(value / correction) + EPS


@dataclass(frozen=True, slots=True)
class Adam:
    weights: Vector
    first: Vector
    second: Vector
    steps: int

    def __post_init__(self) -> None:
        for vector in (self.weights, self.first, self.second):
            if (
                not isinstance(vector, tuple)
                or len(vector) != SIZE
                or any(type(x) is not float or not isfinite(x) for x in vector)
            ):
                raise ValueError("Invalid Adam array")
        if min(self.second) < 0 or type(self.steps) is not int or self.steps < 0:
            raise ValueError("Invalid Adam second moment or step")

    @classmethod
    def initial(cls, seed: int, shard: int) -> Adam:
        return cls(Network.initialize(seed, shard).weights, ZERO, ZERO, 0)

    def advance(self, grads: Vector) -> Adam:
        t = self.steps + 1
        first = tuple(BETA1 * m + (1 - BETA1) * g for m, g in zip(self.first, grads, strict=True))
        second = tuple(
            BETA2 * v + (1 - BETA2) * g * g for v, g in zip(self.second, grads, strict=True)
        )
        rate, correction = RATE / (1 - BETA1**t), 1 - BETA2**t
        return Adam(
            tuple(
                w - rate * m / denominator(v, correction)
                for w, m, v in zip(self.weights, first, second, strict=True)
            ),
            first,
            second,
            t,
        )

    def learn(self, samples: Samples) -> Adam:
        state = self
        for _ in range(PASSES):
            for i in range(0, len(samples), BATCH):
                state = state.advance(gradient(state.weights, samples[i : i + BATCH]))
        return state


@dataclass(frozen=True)
class Prefix:
    """A local trusted receipt is kept separately from the serialized checkpoint."""

    body: bytes
    digest: str

    @classmethod
    def capture(cls, context: str, state: Adam) -> Prefix:
        raw = json.dumps(
            [context, state.weights, state.first, state.second, state.steps],
            allow_nan=False,
            separators=(",", ":"),
        ).encode()
        return cls(raw, sha256(raw).hexdigest())

    def read(self, context: str) -> Adam:
        if sha256(self.body).hexdigest() != self.digest:
            raise ValueError("Checkpoint digest mismatch")
        saved, w, m, v, t = json.loads(self.body)
        if saved != context:
            raise ValueError("Wrong checkpoint context")
        return Adam(tuple(w), tuple(m), tuple(v), t)


def compare_state(a: Adam, b: Adam) -> dict[str, float]:
    return {
        "weights": distance(a.weights, b.weights),
        "first": distance(a.first, b.first),
        "second": distance(a.second, b.second),
        "steps": abs(a.steps - b.steps),
    }


def variants(clean: Adam, original: Adam, restored: Adam) -> dict[str, Adam]:
    # Construct a stress control deliberately matching a single zero-gradient step.
    scale = 1 - BETA2 ** (clean.steps + 1)
    rescaled = tuple(
        m * denominator(BETA2 * v_old, scale) / denominator(BETA2 * v, scale)
        for m, v, v_old in zip(clean.first, clean.second, original.second, strict=True)
    )
    return {
        "second": replace(clean, second=original.second),
        "both": replace(clean, first=original.first, second=original.second),
        "cancel": replace(clean, first=rescaled, second=original.second),
        "counter": replace(clean, steps=original.steps),
        "replay": restored,
    }


def diagnose(clean: Adam, candidate: Adam) -> dict[str, Any]:
    """Three independent copies. The paired inference assumes equal weights and counters."""
    gaps = []
    for g in (0.0, PROBE, -PROBE):
        delta = (g,) * SIZE
        gaps.append(distance(clean.advance(delta).weights, candidate.advance(delta).weights))
    return {
        "state": compare_state(clean, candidate),
        "exact": clean == candidate,
        "probes": gaps,
        "zero_detected": gaps[0] > ATOL,
        "pair_detected": max(gaps[1:]) > ATOL,
        "comparable": clean.steps == candidate.steps and clean.weights == candidate.weights,
    }


def _fit(data: Data, state: Adam, owners: tuple[int, ...]) -> Adam:
    for owner in owners:
        for session in (1, 2):
            state = state.learn(data.parts[owner, session])
    return state


def _labels(models: tuple[Adam, ...], test: Samples) -> tuple[int, ...]:
    return classify(tuple(Network(m.weights, ZERO).predict(test) for m in models))


class AdamStudy:
    def __init__(self, dataset: str, seed: int) -> None:
        if type(seed) is not int or seed not in SEEDS:
            raise ValueError("Unsupported initial weights")
        self.data = load_data(dataset)
        self.seed = seed
        self.prefixes: dict[tuple[int, int], Prefix] = {}
        models = []
        for shard in range(SHARDS):
            state = Adam.initial(seed, shard)
            owners = self.data.owners[shard::SHARDS]
            for pos, owner in enumerate(owners):
                self.prefixes[shard, pos] = Prefix.capture(self.context(shard, owners[:pos]), state)
                state = _fit(self.data, state, (owner,))
            models.append(state)
        self.original = tuple(models)
        self.before = _labels(self.original, self.data.test)
        self.truth = tuple(y for y, _ in self.data.test)

    def context(self, shard: int, owners: tuple[int, ...]) -> str:
        return json.dumps(
            [
                SCHEMA,
                self.data.digest,
                self.seed,
                shard,
                owners,
                BETA1,
                BETA2,
                RATE,
                EPS,
                BATCH,
                PASSES,
            ]
        )

    def run(self, owner: int) -> tuple[dict[str, Any], Adam]:
        if type(owner) is not int or owner not in self.data.owners:
            raise ValueError("Participant outside training set")
        pos, shard = divmod(self.data.owners.index(owner), SHARDS)
        route = self.data.owners[shard::SHARDS]
        kept = route[:pos] + route[pos + 1 :]
        # Clean oracle: no original states are used for the affected shard.
        ref = _fit(self.data, Adam.initial(self.seed, shard), kept)
        saved = self.prefixes[shard, pos]
        prefix = saved.read(self.context(shard, route[:pos]))
        restored = _fit(self.data, prefix, route[pos + 1 :])
        old = self.original[shard]
        clean = (*self.original[:shard], ref, *self.original[shard + 1 :])
        actual = (*self.original[:shard], restored, *self.original[shard + 1 :])
        gold = _labels(clean, self.data.test)
        observed = _labels(actual, self.data.test)
        # A non-synthetic continuation on a retained batch, on a disposable branch.
        batch = self.data.parts[kept[0], 1][:BATCH]
        update = ref.advance(gradient(ref.weights, batch))
        check = restored.advance(gradient(restored.weights, batch))
        cases = variants(ref, old, restored)
        diagnostics = {k: diagnose(ref, v) for k, v in cases.items()}
        stale = cases["both"]
        stale_step = stale.advance(gradient(stale.weights, batch))
        result = dict(
            schema=SCHEMA,
            dataset=self.data.name,
            seed=self.seed,
            owner=owner,
            shard=shard + 1,
            data_sha256=self.data.digest,
            checkpoint_sha256=saved.digest,
            removed_rows=sum(len(self.data.parts[owner, s]) for s in (1, 2)),
            test_rows=len(gold),
            labels=sha256(bytes(gold)).hexdigest(),
            correct=len(gold) - differences(gold, self.truth),
            before_correct=len(gold) - differences(self.before, self.truth),
            before_changes=differences(self.before, gold),
            after_changes=differences(observed, gold),
            prefix_owners=list(route[:pos]),
            replayed_owners=list(route[pos + 1 :]),
            full_steps=ref.steps,
            replay_steps=restored.steps - prefix.steps,
            continued_owner=kept[0],
            continued_gap=compare_state(update, check),
            stale_continued_gap=compare_state(update, stale_step),
            cases=diagnostics,
            threshold=ATOL,
            gradient=PROBE,
            passed=restored == ref and observed == gold and update == check,
        )
        return result, ref


def run_adam(dataset: str, seed: int, owner: int) -> dict[str, Any]:
    # The margin experiment is optional for batch verification of the original protocol.
    from erasemap.adam_margin import measure
    from erasemap.adam_rollback import replay

    study = AdamStudy(dataset, seed)
    result, reference = study.run(owner)
    shard = result["shard"] - 1
    route = tuple(i for i in study.data.owners[shard::SHARDS] if i != owner)
    result["rollback"] = replay(
        reference,
        study.original[shard],
        study.data.parts[route[0], 1][:BATCH],
        owner,
        seed,
        study.context(shard, route).encode(),
    )
    result["sensitivity"] = [measure(reference, rho) for rho in (1e-5, 1e-4, 1e-3, 1e-2, 1e-1)]
    return result
