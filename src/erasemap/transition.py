"""Replay and validate publication constraints for a fixed, clean query vector."""

from erasemap.basket import bank, init, load, train
from erasemap.catalog import catalogue, quant, scores, top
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
