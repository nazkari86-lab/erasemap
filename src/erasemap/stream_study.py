"""Cumulative erasure, delayed rows and authenticated rollback on two public datasets."""

from __future__ import annotations

from collections.abc import Callable
from hashlib import sha256
from typing import Any

from erasemap.continuation import differences
from erasemap.neural_replay import Ensemble, delta
from erasemap.neural_state import SEEDS, Network, Scores, classify, steps
from erasemap.stream_archive import Chain, Unverified
from erasemap.stream_data import Data, Route, load_data

SCHEMA = "erasemap.stream.v1"
Reference = Callable[[dict[str, Any], Ensemble], None]


def _refit(data: Data, seed: int, active: Route) -> Ensemble:
    states = []
    for shard, path in enumerate(data.routes(active)):
        model = Network.initialize(seed, shard)
        for block in path:
            model = model.learn(data.parts[block])
        states.append(model)
    return tuple(states)


def run_stream(
    name: str, seed: int, start: int, reference: Reference | None = None
) -> dict[str, Any]:
    if type(seed) is not int or seed not in SEEDS:
        raise ValueError("Unknown stream initialization")
    data = load_data(name)
    order = data.events(start)
    labels = tuple(y for y, _ in data.test)
    initial = data.arrivals(0)
    arrived = initial
    banned: tuple[int, ...] = ()
    late: Route = ()
    chains = {k: Chain(data, seed, "bounded" if k == "fault" else k)
              for k in ("all", "bounded", "fault", "shards")}
    last = {k: v.advance() for k, v in chains.items()}
    original = last["fault"].archive
    cache: dict[tuple[float, ...], Scores] = {}

    def predictions(states: Ensemble) -> tuple[int, ...]:
        outputs = []
        for model in states:
            if model.weights not in cache:
                if len(cache) >= 24:
                    cache.pop(next(iter(cache)))
                cache[model.weights] = model.predict(data.test)
            outputs.append(cache[model.weights])
        return classify(tuple(outputs))

    def count(blocks: Route) -> int:
        return sum(len(data.parts[k]) for k in blocks)

    def cost(blocks: Route) -> int:
        return sum(steps(len(data.parts[k])) for k in blocks)

    cases: list[dict[str, Any]] = []
    for turn, owner in enumerate(order, 1):
        banned += (owner,)
        incoming = data.arrivals(turn)
        blocked = tuple(k for k in incoming if k[0] in banned)
        removed = tuple(k for k in arrived if k[0] == owner)
        late += blocked
        arrived += incoming
        kept = tuple(k for k in arrived if k[0] not in banned)
        clean = _refit(data, seed, kept)
        truth = predictions(clean)
        info = dict(
            dataset=name, seed=seed, start=start, round=turn, deleted=list(banned),
            training_rows=count(kept), steps=cost(kept),
            correct=len(labels) - differences(labels, truth),
            labels_sha256=sha256(bytes(truth)).hexdigest(),
        )
        if reference is not None:
            reference(info, clean)

        def assess(blocks: Route, expected: Ensemble = clean,
                   targets: tuple[int, ...] = truth, active: Route = kept) -> dict[str, Any]:
            model = _refit(data, seed, blocks)
            predicted = predictions(model)
            extra = tuple(k for k in blocks if k not in active)
            if tuple(k for k in blocks if k not in extra) != active:
                raise ValueError("Lost or reordered retained rows")
            return dict(
                rows=count(extra), owners=sorted({k[0] for k in extra}), steps=cost(blocks),
                changed=differences(targets, predicted), exact=model == expected,
                correct=len(labels) - differences(labels, predicted), gap=delta(expected, model),
            )

        # Restore the first snapshot, then ingest all second sessions, applying
        # either only this deletion or all deletions without blocking late data.
        stale = assess(tuple(k for k in arrived if k[0] != owner))
        delayed = assess(tuple(k for k in arrived if k[0] not in banned or k in late))
        corrupt = turn % 2 == 0
        bad, key = chains["fault"].fault(last["fault"].archive, owner, corrupt)
        # A previous, genuine manifest is always one or more releases behind here.
        previous = last["fault"].archive
        for method, chain in chains.items():
            last[method] = chain.advance(bad if method == "fault" else last[method].archive, owner)
        fault = chains["fault"]
        current = fault.head
        for old in (original, previous):
            try:
                fault.advance(old, next(person for person in data.owners if person not in banned))
            except Unverified as error:
                if "Rollback" not in str(error) or fault.head != current:
                    raise
            else:
                raise ValueError("Stale signed archive was reused")

        # All four variants actually train. The faulty history continues at the next turn.
        methods = {}
        for method, result in last.items():
            answer = predictions(result.state)
            extra = tuple(k for path in result.routes for k in path if k[0] in banned)
            methods[method] = dict(
                rows=count(extra), routes_match=result.routes == data.routes(kept),
                exact=result.state == clean, changed=differences(truth, answer),
                steps=result.steps, prefixes=list(result.prefixes),
                saved_files=len(result.archive.files), gap=delta(clean, result.state),
            )
        cases.append(dict(
            **info, removed=count(removed), incoming=count(incoming), blocked=count(blocked),
            blocked_owners=[p for p, _ in blocked], accepted=count(incoming) - count(blocked),
            stale=stale, delayed=delayed, methods=methods, rollback_rejected=True,
            fault=dict(shard=key[0], position=key[1], mode="corrupt" if corrupt else "missing"),
        ))
    return dict(
        schema=SCHEMA, dataset=name, dataset_sha256=data.digest, seed=seed, start=start,
        initial_rows=count(initial), test_rows=len(data.test), rounds=cases,
        passed=all(x["exact"] and x["routes_match"] and not x["rows"] and not x["changed"]
                   for case in cases for x in case["methods"].values()),
    )
