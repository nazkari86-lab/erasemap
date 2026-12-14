"""Small deterministic CPU MLP. State is plain numbers, never executable checkpoints."""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TypeAlias

from erasemap.continuation import CLASSES, FEATURES
from erasemap.ridge_state import SCALE, Rows

HIDDEN = 12
BATCH = 32
PASSES = 2
RATE = 0.035
MOMENTUM = 0.85
SEEDS = (17, 41, 83)
SHARDS = 4
SCHEMA = "erasemap.har-mlp.1"
B1 = HIDDEN * FEATURES
W2 = B1 + HIDDEN
B2 = W2 + CLASSES * HIDDEN
SIZE = B2 + CLASSES

Vector: TypeAlias = tuple[float, ...]
Samples: TypeAlias = tuple[tuple[int, Vector], ...]
Scores: TypeAlias = tuple[Vector, ...]


def samples(rows: Rows) -> Samples:
    return tuple((r[0] - 1, tuple(x / SCALE for x in r[1:])) for r in rows)


def steps(rows: int) -> int:
    return PASSES * ((rows + BATCH - 1) // BATCH)


def distance(a: Sequence[float], b: Sequence[float]) -> float:
    if not a or not all(map(math.isfinite, a)) or not all(map(math.isfinite, b)):
        raise ValueError("Nonfinite or empty state")
    return max(abs(x - y) for x, y in zip(a, b, strict=True))


@dataclass(frozen=True, slots=True)
class Network:
    weights: Vector
    velocity: Vector

    def __post_init__(self) -> None:
        for vector in (self.weights, self.velocity):
            if (
                not isinstance(vector, tuple)
                or len(vector) != SIZE
                or any(type(v) is not float or not math.isfinite(v) for v in vector)
            ):
                raise ValueError("Malformed network state")

    @classmethod
    def initialize(cls, seed: int, shard: int) -> Network:
        if (
            type(seed) is not int
            or seed not in SEEDS
            or type(shard) is not int
            or not 0 <= shard < SHARDS
        ):
            raise ValueError("Unknown initialization")
        rng = random.Random(seed * 1000 + shard)

        def layer(inputs: int, outputs: int) -> Vector:
            bound = math.sqrt(6 / (inputs + outputs))
            return (
                tuple(rng.uniform(-bound, bound) for _ in range(inputs * outputs))
                + (0.0,) * outputs
            )

        return cls(layer(FEATURES, HIDDEN) + layer(HIDDEN, CLASSES), (0.0,) * SIZE)

    def advance(self, gradient: Vector) -> Network:
        speed = tuple(MOMENTUM * v + g for v, g in zip(self.velocity, gradient, strict=True))
        return Network(tuple(w - RATE * v for w, v in zip(self.weights, speed, strict=True)), speed)

    def learn(self, rows: Samples) -> Network:
        state = self
        for _ in range(PASSES):
            for start in range(0, len(rows), BATCH):
                part = rows[start : start + BATCH]
                state = state.advance(gradient(state.weights, part))
        return state

    def predict(self, rows: Samples) -> Scores:
        layers = split(self.weights)
        return tuple(forward(layers, x)[1] for _, x in rows)


Layers: TypeAlias = tuple[Scores, Vector, Scores, Vector]


def split(w: Vector) -> Layers:
    return (
        tuple(w[i : i + FEATURES] for i in range(0, B1, FEATURES)),
        w[B1:W2],
        tuple(w[i : i + HIDDEN] for i in range(W2, B2, HIDDEN)),
        w[B2:],
    )


def forward(layers: Layers, x: Vector) -> tuple[Vector, Vector]:
    first, b1, second, b2 = layers
    hidden = tuple(
        math.tanh(sum(map(float.__mul__, a, x)) + b) for a, b in zip(first, b1, strict=True)
    )
    scores = tuple(sum(map(float.__mul__, a, hidden)) + b for a, b in zip(second, b2, strict=True))
    return hidden, scores


def gradient(w: Vector, rows: Samples) -> Vector:
    if not rows:
        raise ValueError("Missing minibatch")
    accum = [0.0] * SIZE
    layers = split(w)
    for label, x in rows:
        h, z = forward(layers, x)
        peak = max(z)
        p = [math.exp(a - peak) for a in z]
        normalizer = sum(p)
        dz = [a / normalizer for a in p]
        dz[label] -= 1.0
        dh = [0.0] * HIDDEN
        for j, d in enumerate(dz):
            accum[B2 + j] += d
            for k, hk in enumerate(h):
                idx = W2 + j * HIDDEN + k
                accum[idx] += d * hk
                dh[k] += d * w[idx]
        for k, hk in enumerate(h):
            d = dh[k] * (1.0 - hk * hk)
            accum[B1 + k] += d
            offset = k * FEATURES
            for i, a in enumerate(x):
                accum[offset + i] += d * a
    return tuple(d / len(rows) for d in accum)


def classify(predictions: tuple[Scores, ...]) -> tuple[int, ...]:
    if len(predictions) != SHARDS:
        raise ValueError("Incomplete ensemble")
    result = []
    for row in zip(*predictions, strict=True):
        scores = [sum(col) / SHARDS for col in zip(*row, strict=True)]
        result.append(scores.index(max(scores)))
    return tuple(result)


def check_fork(clean: Network, candidate: Network) -> float:
    """Zero means a real step on a zero gradient, not skipping the optimizer."""
    zero = (0.0,) * SIZE
    return distance(clean.advance(zero).weights, candidate.advance(zero).weights)
