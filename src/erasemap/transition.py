"""Replay and validate publication constraints for a fixed, clean query vector."""

import re

from erasemap.basket import bank, init, load, train
from erasemap.bounded import Manifest
from erasemap.catalog import catalogue, quant, scores, top
from erasemap.overlay import Overlay
from erasemap.publication import schedule


def tables(source, owner):
    data = load(source)
    if owner not in set(data.owners):
        raise ValueError("Unknown history")
    model, _ = train(data, data.remove(owner))
    keys = list(dict.fromkeys(e[0] for user, e in data.test if user != owner))
    return catalogue(bank(source).current), catalogue(model), keys, model


def example(owner=161):
    context = {161: 3712, 1: 1638}[owner]
    old, clean, keys, model = tables("click", owner)
    keys = [context] + ([3113] if owner == 1 else [])
    queries = [quant(model.get(key, init(key))) for key in keys]
    a = [scores(old, q) for q in queries]
    b = [scores(clean, q) for q in queries]
    plan = schedule(a, b)
    if plan["excluded"]:
        raise ValueError("Different endpoint sets")
    dirty = [i for i, v in enumerate(old) if clean[i] != v]
    batches = [dirty[i : i + 32] for i in range(0, len(dirty), 32)]

    def replay(groups):
        state = [list(x) for x in a]
        timeline = []
        done = 0
        for group in [[], *groups]:
            for idx in group:
                for x, y in zip(state, b, strict=True):
                    x[idx] = y[idx]
            done += len(group)
            rankings = [top(x) for x in state]
            if not timeline or timeline[-1]["tops"] != rankings or done == len(dirty):
                timeline.append(dict(at=done, tops=rankings))
        assert all(tuple(x) == y for x, y in zip(state, b, strict=True))
        return timeline

    groups = plan["groups"] + [
        [i] for i in sorted(set(dirty) - {x for g in plan["groups"] for x in g})
    ]
    checked = replay(groups)
    assert all([set(lst) for lst in s["tops"]] == [set(top(x)) for x in a] for s in checked)
    return dict(
        owner=owner,
        contexts=keys,
        changed=len(dirty),
        before=list(map(top, a)),
        after=list(map(top, b)),
        ordinary=replay(batches),
        planned=checked,
        edges=plan["edges"],
        joint=[g for g in groups if len(g) > 1],
        scope="fixed_queries_only",
    )


def new_query(owner, vector):
    """The vector need not have been available when the replacements were prepared."""
    old, clean, _, _ = tables("click", owner)
    view = Overlay.freeze(old, clean)
    if not isinstance(vector, str) or len(vector) > 96:
        raise ValueError("Expected a short vector")
    coords = vector.replace(",", " ").split()
    if len(coords) != 8 or any(not re.fullmatch(r"[+-]?[0-9]{1,5}", x) for x in coords):
        raise ValueError("Expected eight integers")
    q = tuple(map(int, coords))
    if max(map(abs, q)) > 32767:
        raise ValueError("Coordinate out of range")
    manifest = Manifest.freeze(old, clean)
    goal = scores(clean, q)
    target = top(goal)
    truth = [(-goal[j], j) for j in target]
    state = list(old)
    stages = []
    done = 0
    while True:
        ranked, width = view.bind(state).query(q)
        snapshot = manifest.bind(state)
        selected, reads = snapshot.query(q, clean.__getitem__)
        if selected != truth or ranked != truth:
            raise ValueError("Unexpected retrieval mismatch")
        stages.append(
            dict(
                at=done,
                raw=top(scores(state, q)),
                served=[j for _, j in selected],
                prefix=width,
                pending=len(snapshot.pending),
                fetched=reads,
            )
        )
        batch = view.patches[done : done + 32]
        if not batch:
            break
        for j, point in batch:
            state[j] = point
        done += len(batch)
    return dict(
        owner=owner,
        query=q,
        changes=done,
        catalog_size=len(old),
        pending=sum(s["pending"] for s in stages),
        fetched=sum(len(s["fetched"]) for s in stages),
        target=target,
        stages=stages,
        raw_errors=sum(s["raw"] != target for s in stages),
        errors=sum(s["served"] != target for s in stages),
    )
