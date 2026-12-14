"""Continue both refits of a disposable Qdrant HAR snapshot. Never use user stores."""

import random
from dataclasses import replace

from erasemap.adam_study import Adam, _fit
from erasemap.adaptive_labels import Router
from erasemap.label_design import plan
from erasemap.label_shadow import shadow_plan
from erasemap.label_study import SELECTION_SEED, Ensemble, select_pairs
from erasemap.neural_state import gradient
from experiments.run_adaptive_labels import ORACLE
from experiments.run_continuation import compare
from experiments.run_labels import read_gzip


def advance_restored(study, owner, live, restored):
    """Only copy the two moment arrays from the recovered refit into a local fork."""
    data = study.data
    shard = data.owners.index(owner) % 4
    kept = tuple(p for p in data.owners[shard::4] if p != owner)
    start = live[shard]
    batches = [
        b for p in kept for s in (1, 2) for b in (data.parts[p, s][:32], data.parts[p, s][-32:])
    ]

    def network(state):
        return Ensemble((*live[:shard], state, *live[shard + 1 :]))

    def step(state, b):
        return state.advance(gradient(state.weights, b))

    allowed = [step(start, b) for b in batches]
    pool = tuple(x for _, x in data.test)
    ids = list(range(len(pool)))
    random.Random(SELECTION_SEED).shuffle(ids)
    pairs = select_pairs(network(allowed[0])(pool), ids)
    anchors = tuple(pool[i] for pair in pairs[:4] for i in pair)
    bank, clean, _, _ = plan([network(s) for s in allowed], anchors)
    init = Adam.initial(study.seed, shard)
    proxies = []
    for source in (init, _fit(data, start, kept[:1]), _fit(data, init, kept[:-1])):
        state = replace(start, first=source.first, second=source.second)
        proxies.extend(network(step(state, b))(bank) for b in batches)
    orders = shadow_plan(clean, proxies)
    policies = [
        Router(clean, proxies, 6, orders[k][:2], t) for t, k in enumerate(("shadow", "shadow3"))
    ]
    old = restored[shard]
    hybrid = replace(start, first=old.first, second=old.second)
    if (
        hybrid == start
        or hybrid.weights != start.weights
        or hybrid.steps != start.steps
        or network(hybrid)(pool) != network(start)(pool)
    ):
        raise ValueError("Expected identical initial predictions and mismatching Adam buffers")
    dirty = [network(step(hybrid, b)) for b in batches]
    # Evaluate by calling the classifier on one chosen point at a time.
    traces = [[p.run(lambda j, m=m: m((bank[j],))[0], 16) for m in dirty] for p in policies]
    actual = [m(bank) for m in dirty]
    reference = next(
        r
        for r in read_gzip(ORACLE)["cases"]
        if (r["dataset"], r["seed"], r["owner"]) == ("har", study.seed, owner)
    )
    for k, rows in (("clean", clean), ("stale", actual), ("shadows", proxies)):
        compare(reference[k], rows)
    for p, runs in zip(policies, traces, strict=True):
        compare(runs, [p.run(row.__getitem__, 16) for row in actual])
    # Repair only the affected shard using the last trusted state before the
    # excluded participant. Do not infer a repaired state from ambiguous labels.
    route = data.owners[shard::4]
    pos = route.index(owner)
    saved = study.prefixes[shard, pos].read(study.context(shard, route[:pos]))
    repaired = _fit(data, saved, route[pos + 1 :])
    if repaired != start or any(
        step(repaired, b) != v for b, v in zip(batches, allowed, strict=True)
    ):
        raise ValueError("Replay and full refit disagree after repair")
    thresholds = [[p.guarantee(row) for row in actual] for p in policies]
    return dict(
        repair=dict(
            matched=len(allowed),
            steps=repaired.steps - saved.steps,
            full_shard_steps=start.steps,
            state_equal=repaired == start,
        ),
        exact=thresholds[0],
        one=thresholds[1],
        traces=traces,
        points=len(bank),
        arms=len(dirty),
        unchanged_before=len(pool),
        torch_bank_agrees=True,
        hits={str(b): [sum(0 < k <= b for k in v) for v in thresholds] for b in (4, 8, 16)},
    )
