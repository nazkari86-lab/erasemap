"""A scalar AdamW consistency test, for exact arithmetic reasoning only.

These helpers must not certify deletion. A rounded float can conceal a changed moment.
Inputs to decode are the two observed parameter values after independent one-step forks.
"""

from dataclasses import dataclass
from math import isfinite, sqrt


@dataclass(frozen=True)
class Probe:
    t: int  # index of the next step, starting at 1
    rate: float
    amplitude: float = 0.001
    beta1: float = 0.9
    beta2: float = 0.999
    eps: float = 1e-8
    decay: float = 0.01

    def __post_init__(self):
        a = (self.rate, self.amplitude, self.beta1, self.beta2, self.eps)
        if (
            type(self.t) is not int
            or self.t < 1
            or not all(isfinite(x) and x > 0 for x in a)
            or max(self.beta1, self.beta2) >= 1
            or not isfinite(self.decay)
            or self.decay < 0
        ):
            raise ValueError("Invalid AdamW configuration")

    def simulate(self, w, m, v):
        if not all(map(isfinite, (w, m, v))) or v < 0:
            raise ValueError("Invalid state")
        a, b, g = self.beta1, self.beta2, self.amplitude
        den = sqrt((b * v + (1 - b) * g * g) / (1 - b**self.t)) + self.eps
        return tuple(
            (1 - self.rate * self.decay) * w
            - self.rate * (a * m + sign * (1 - a) * g) / (1 - a**self.t) / den
            for sign in (1, -1)
        )

    def decode(self, w, plus, minus):
        a, b, g = self.beta1, self.beta2, self.amplitude
        u, p = (
            ((1 - self.rate * self.decay) * w - y) * (1 - a**self.t) / self.rate
            for y in (plus, minus)
        )
        if not all(map(isfinite, (u, p, u - p))) or u <= p:
            raise ValueError("Indistinguishable or invalid observations")
        den = 2 * (1 - a) * g / (u - p)
        m = (u + p) * den / (2 * a)
        v = ((den - self.eps) * (den - self.eps) * (1 - b**self.t) - (1 - b) * g * g) / b
        if not isfinite(m) or not isfinite(v) or v < 0 or den < self.eps:
            raise ValueError("No physical solution at this precision")
        return m, v
