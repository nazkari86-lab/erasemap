"""A single trusted bit of continuation metadata, conditional on an audit policy."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from itertools import chain

from erasemap.adaptive_labels import Router

Conflict = tuple[int, tuple[int, ...]]


@dataclass(frozen=True)
class Allocation:
    bits: tuple[int, ...]
    score: int
    ties: int


@lru_cache(maxsize=16)
def _columns(n: int) -> tuple[int, ...]:
    """Each bit position encodes one complete assignment with x[0]=0."""
    size = 1 << (n - 1)
    full = (1 << size) - 1
    return (0, *(full // ((1 << (1 << j)) + 1) << (1 << j) for j in reversed(range(n - 1))))


@lru_cache(maxsize=16)
def _balanced(n: int) -> int:
    """Uniformly split an even menu. Also suppress singleton markers for n>=4."""
    if n % 2:
        raise ValueError("Expected even size for a balanced marker")
    return int.from_bytes(
        bytes(
            sum(1 << bit for bit in range(8) if (8 * j + bit).bit_count() == n // 2)
            for j in range(((1 << (n - 1)) + 7) // 8)
        ),
        "little",
    ) & ((1 << (1 << (n - 1))) - 1)


def optimize(n: int, conflicts: Iterable[Conflict], *, balanced: bool = False) -> Allocation:
    """Find an exact optimum, with a deterministic lexicographic tiebreak."""
    if type(n) is not int or not 1 <= n <= 16:
        raise ValueError("Expected 1..16 training alternatives")
    columns = _columns(n)
    full = (1 << (1 << (n - 1))) - 1
    layers: list[int] = []
    for i, others in conflicts:
        if any(type(k) is not int or not 0 <= k < n for k in chain((i,), others)):
            raise ValueError("Unknown training alternative")
        carry = full
        for j in others:
            carry &= columns[i] ^ columns[j]
        # Add the indicator independently in every lane.
        for k, v in enumerate(layers):
            if not carry:
                break
            layers[k], carry = v ^ carry, v & carry
        if carry:
            layers.append(carry)
    best = _balanced(n) if balanced else full
    score = 0
    for layer in reversed(layers):
        score *= 2
        if best & layer:
            best &= layer
            score += 1
    index = (best & -best).bit_length() - 1
    return Allocation(tuple((col >> index) & 1 for col in columns), score, best.bit_count())


def conflicts_for(plan: Router, rows: Sequence[Sequence[int]], budget: int) -> list[Conflict]:
    """For each fault, union the clean continuations reachable through any common transcript."""
    if type(budget) is not int or not len(plan.prefix) <= budget <= 16 or budget < 1:
        raise ValueError("Budget must include routing probes and fit the 16-query limit")
    if not rows or len(rows) % plan.n:
        raise ValueError("Expected complete groups of candidates in policy order")
    result = []
    for pos, row in enumerate(rows):
        if len(row) != plan.width or any(
            type(v) is not int or not 0 <= v < plan.classes for v in row
        ):
            raise ValueError("Invalid response")
        exact = tuple(row[j] for j in plan.prefix)
        paths = [exact]
        if plan.t:
            paths.extend(
                (*exact[:i], y, *exact[i + 1 :])
                for i, a in enumerate(exact)
                for y in range(plan.classes)
                if a != y
            )
        possible = 0
        for key in paths:
            # Candidate spends its sole possible corruption either in the
            # prefix or in the fixed tail. The clean row has its own allowance.
            a, b, c = plan.all, 0, 0
            for k, j in enumerate(plan.route(key)[:budget]):
                front = k < len(key)
                y = key[k] if front else row[j]
                mask = plan.labels[j][y]
                if not front and key == exact and plan.t:
                    c = (c & mask) | (b & ~mask)
                if plan.t:
                    b = (b & mask) | (a & ~mask)
                a &= mask
                if not (a | b | c):
                    break
            possible |= a | b | c
        result.append((pos % plan.n, tuple(j for j in range(plan.n) if (possible >> j) & 1)))
    return result


def separated(conflicts: Iterable[Conflict], codes: Sequence[int]) -> list[bool]:
    return [all(codes[j] != codes[i] for j in neighbors) for i, neighbors in conflicts]
