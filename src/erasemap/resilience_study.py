"""Compare online placement, parity and fallback over the same sequence of events."""

from __future__ import annotations

from hashlib import sha256
from typing import Any

from erasemap.continuation import differences
from erasemap.neural_state import SEEDS, classify, steps
from erasemap.resilient_replay import PACK, PARITY, Resilient
from erasemap.stream_data import ROUNDS, load_data
from erasemap.stream_layout import POLICIES
from erasemap.stream_study import Reference, _refit

SCHEMA = "erasemap.resilience.v1"


def run_resilience(
    name: str, seed: int, start: int, reference: Reference | None = None
) -> dict[str, Any]:
    if type(seed) is not int or seed not in SEEDS:
        raise ValueError("Unknown seed")
    data = load_data(name)
    requests = data.events(start)
    methods = [
        (policy + ("_fault" if fault else ""), policy, fault)
        for policy in POLICIES for fault in (False, True)
    ]
    runs = {key: Resilient(data, seed, policy) for key, policy, _ in methods}
    last = {key: chain.advance() for key, chain in runs.items()}
    arrived = data.arrivals(0)
    rows: list[dict[str, Any]] = []
    for turn, owner in enumerate(requests, 1):
        deleted = requests[:turn]
        arrived += data.arrivals(turn)
        active = tuple(block for block in arrived if block[0] not in deleted)
        truth = _refit(data, seed, active)
        predictions = classify(tuple(m.predict(data.test) for m in truth))
        labels = tuple(y for y, _ in data.test)
        info = dict(
            dataset=name, seed=seed, start=start, round=turn, deleted=list(deleted),
            training_rows=sum(len(data.parts[k]) for k in active),
            steps=sum(steps(len(data.parts[k])) for k in active),
            correct=len(labels) - differences(labels, predictions),
            labels_sha256=sha256(bytes(predictions)).hexdigest(),
        )
        if reference:
            reference(info, truth)
        results: dict[str, dict[str, Any]] = {}
        for key, policy, fault in methods:
            before = last[key]
            old = before.archive
            lost = None
            if fault:
                old, lost = before.fault(owner, turn % 2 == 0)
            result = runs[key].advance(old, owner)
            last[key] = result
            current = result.archive
            work = result.work
            extras = sum(
                len(data.parts[k]) for route in result.routes for k in route if k[0] in deleted
            )
            exact = result.state == truth
            # Identical parameters and identical inputs imply identical deterministic scores.
            outputs = predictions if exact else classify(
                tuple(m.predict(data.test) for m in result.state)
            )
            source = before.archive
            expected = () if lost is None else (lost,)
            if result.recovery.bad != expected:
                raise ValueError("Fault inventory mismatch")
            if PARITY in source.files and fault:
                baseline = results[policy]
                if work != baseline["steps"] or current.files != last[policy].archive.files:
                    raise ValueError("Single-loss parity invariant failed")
            results[key] = dict(
                steps=work, exact=exact, rows=extras,
                routes_match=result.routes == data.routes(active),
                changed=differences(outputs, predictions), start=list(result.start),
                slots=len(source.files), payload_bytes=sum(map(len, source.files.values())),
                metadata_bytes=len(source.manifest) + len(source.signature),
                layout=[list(x) for x in sorted(source.files) if x != PARITY],
                lost=list(lost) if lost else None, repaired=result.recovery.repaired is not None,
                xor_reads=result.recovery.parity_reads,
            )
        rows.append(dict(**info, mode="missing" if turn % 2 else "corrupt", methods=results))
    return dict(
        schema=SCHEMA, dataset=name, seed=seed, start=start, dataset_sha256=data.digest,
        test_rows=len(data.test), state_bytes=PACK.size, rounds=rows,
        passed=len(rows) == ROUNDS and all(
            m["exact"] and m["routes_match"] and m["rows"] == 0
            and m["changed"] == 0 and m["slots"] <= 12
            for row in rows for m in row["methods"].values()
        ),
    )
