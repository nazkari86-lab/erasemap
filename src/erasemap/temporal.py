from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from enum import StrEnum


class RSEVerdict(StrEnum):
    SNAPSHOT_INCOMPLETE = "SNAPSHOT_INCOMPLETE"
    REGENERATION_RISK = "REGENERATION_RISK"
    INCOMPLETE_COVERAGE = "INCOMPLETE_COVERAGE"
    STATE_LIMIT = "STATE_LIMIT"
    RSE_VERIFIED = "RSE_VERIFIED"


@dataclass(frozen=True, slots=True)
class TemporalTransition:
    id: str
    requires: frozenset[str]
    adds: frozenset[str]
    removes: frozenset[str] = frozenset()
    forbids: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        if not self.id:
            raise ValueError("transition id is required")
        if not self.adds and not self.removes:
            raise ValueError("transition must change at least one fact")
        if self.adds & self.removes:
            raise ValueError("transition cannot add and remove the same fact")
        if self.requires & self.forbids:
            raise ValueError("transition cannot require and forbid the same fact")

    def apply(self, state: frozenset[str]) -> frozenset[str] | None:
        if not self.requires <= state or self.forbids & state:
            return None
        result = (state - self.removes) | self.adds
        return result if result != state else None


@dataclass(frozen=True, slots=True)
class TransitionObservation:
    id: str
    sensor_id: str
    transition_id: str
    verified: bool

    def __post_init__(self) -> None:
        if not self.id or not self.sensor_id or not self.transition_id:
            raise ValueError("observation id, sensor, and transition are required")


@dataclass(frozen=True, slots=True)
class TransitionCoverage:
    required_sensor_ids: frozenset[str]
    observations: tuple[TransitionObservation, ...]

    def __post_init__(self) -> None:
        if not self.required_sensor_ids:
            raise ValueError("at least one transition sensor is required")
        observation_ids = [item.id for item in self.observations]
        if len(observation_ids) != len(set(observation_ids)):
            raise ValueError("duplicate transition observation id")


@dataclass(frozen=True, slots=True)
class CoverageReport:
    complete: bool
    missing_sensor_ids: tuple[str, ...]
    unobserved_transition_ids: tuple[str, ...]
    unregistered_transition_ids: tuple[str, ...]
    unverified_observation_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RSEProtocol:
    protocol_id: str
    residual_facts: frozenset[str]
    max_reachable_states: int = 65_536

    def __post_init__(self) -> None:
        if not self.protocol_id or not self.residual_facts:
            raise ValueError("protocol id and residual facts are required")
        if self.max_reachable_states <= 0:
            raise ValueError("max reachable states must be positive")


@dataclass(frozen=True, slots=True)
class RSEReport:
    verdict: RSEVerdict
    snapshot_complete: bool
    coverage: CoverageReport
    reachable_state_count: int
    shortest_witness: tuple[str, ...] | None
    witness_state: frozenset[str] | None


class ReachableStateLimitError(ValueError):
    def __init__(self, coverage: CoverageReport, visited: int) -> None:
        super().__init__("reachable-state limit exceeded")
        self.report = RSEReport(RSEVerdict.STATE_LIMIT, True, coverage, visited, None, None)


def evaluate_coverage(
    transitions: tuple[TemporalTransition, ...], coverage: TransitionCoverage
) -> CoverageReport:
    transition_ids = {item.id for item in transitions}
    observed_sensors = {item.sensor_id for item in coverage.observations if item.verified}
    observed_transitions = {item.transition_id for item in coverage.observations if item.verified}
    missing = tuple(sorted(coverage.required_sensor_ids - observed_sensors))
    unobserved = tuple(sorted(transition_ids - observed_transitions))
    unregistered = tuple(
        sorted(
            {
                item.transition_id
                for item in coverage.observations
                if item.transition_id not in transition_ids
            }
        )
    )
    unverified = tuple(sorted(item.id for item in coverage.observations if not item.verified))
    return CoverageReport(
        complete=not missing and not unobserved and not unregistered and not unverified,
        missing_sensor_ids=missing,
        unobserved_transition_ids=unobserved,
        unregistered_transition_ids=unregistered,
        unverified_observation_ids=unverified,
    )


def evaluate_rse(
    initial_state: frozenset[str],
    transitions: tuple[TemporalTransition, ...],
    coverage: TransitionCoverage,
    protocol: RSEProtocol,
    *,
    guarded_transition_ids: frozenset[str] = frozenset(),
) -> RSEReport:
    transition_ids = [item.id for item in transitions]
    if len(transition_ids) != len(set(transition_ids)):
        raise ValueError("duplicate transition id")
    unknown_guards = guarded_transition_ids - set(transition_ids)
    if unknown_guards:
        raise ValueError(f"guard targets unknown transition: {min(unknown_guards)}")

    coverage_report = evaluate_coverage(transitions, coverage)
    if initial_state & protocol.residual_facts:
        return RSEReport(
            verdict=RSEVerdict.SNAPSHOT_INCOMPLETE,
            snapshot_complete=False,
            coverage=coverage_report,
            reachable_state_count=1,
            shortest_witness=(),
            witness_state=initial_state,
        )

    ordered = tuple(sorted(transitions, key=lambda item: item.id))
    queue: deque[tuple[frozenset[str], tuple[str, ...]]] = deque([(initial_state, ())])
    visited = {initial_state}
    while queue:
        state, path = queue.popleft()
        for transition in ordered:
            if transition.id in guarded_transition_ids:
                continue
            next_state = transition.apply(state)
            if next_state is None or next_state in visited:
                continue
            next_path = (*path, transition.id)
            if next_state & protocol.residual_facts:
                return RSEReport(
                    verdict=RSEVerdict.REGENERATION_RISK,
                    snapshot_complete=True,
                    coverage=coverage_report,
                    reachable_state_count=len(visited) + 1,
                    shortest_witness=next_path,
                    witness_state=next_state,
                )
            if len(visited) == protocol.max_reachable_states:
                raise ReachableStateLimitError(coverage_report, len(visited))
            visited.add(next_state)
            queue.append((next_state, next_path))

    verdict = (
        RSEVerdict.RSE_VERIFIED if coverage_report.complete else RSEVerdict.INCOMPLETE_COVERAGE
    )
    return RSEReport(
        verdict=verdict,
        snapshot_complete=True,
        coverage=coverage_report,
        reachable_state_count=len(visited),
        shortest_witness=None,
        witness_state=None,
    )
