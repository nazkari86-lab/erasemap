"""Census of stale query embeddings after each single-history deletion in both UCI slices."""

from collections import Counter

import numpy as np

from erasemap.basket import bank, indexed, init, links, load
from erasemap.bounded import checked_queries, resolve
from erasemap.catalog import SIZE, K, catalogue, quant, sql_replay
from scripts.audit_bank77 import require


def rank(rows, table):
    # 8 coordinates bounded by 1023. Multiplying by 4096 fits int64.
    scores = np.asarray(rows, dtype=np.int64) @ table.T
    keys = np.arange(SIZE) - scores * SIZE
    ids = np.argpartition(keys, K - 1, axis=1)[:, :K]
    order = np.argsort(np.take_along_axis(keys, ids, axis=1), axis=1)
    ids = np.take_along_axis(ids, order, axis=1)
    return ids, np.take_along_axis(scores, ids, axis=1)


def evaluate(source, owner):
    data, archive = load(source), bank(source)
    deleted = data.remove(owner)
    reference, returned = sql_replay(data, owner)
    model, steps, _ = indexed(data, deleted, archive, links(source))
    require(returned == len(deleted) and model == reference, "Restore or training mismatch")
    require(deleted.isdisjoint(steps), "Replayed deleted event")
    keys = list(dict.fromkeys(e[0] for u, e in data.test if u != owner))[32:]
    before = [quant(archive.current.get(j, init(j))) for j in keys]
    targets = {str(j): quant(model.get(j, init(j))) for j in keys}
    fixed, changed = checked_queries(before, [str(j) for j in keys], targets, 8)
    oracle = [quant(reference.get(j, init(j))) for j in keys]
    require(list(fixed) == oracle, "Wrong query vector")
    require(changed == [i for i, q in enumerate(oracle) if q != before[i]], "Wrong replacements")
    # Use a fully rebuilt table in both arms to isolate the query side.
    table = np.asarray(catalogue(reference), dtype=np.int64)
    clean = catalogue(model)
    live = np.asarray(clean, dtype=np.int64)
    expected = np.asarray(oracle, dtype=np.int64) @ table.T
    truth = np.argsort(-expected, kind="stable", axis=1)[:, :K]
    values = np.take_along_axis(expected, truth, axis=1)
    ids, scores = rank(fixed, live)
    require(np.array_equal(ids, truth) and np.array_equal(scores, values), "Incorrect answer")
    # Separately exercise the actual bounded reader mid-write for the first held-out key.
    old = catalogue(archive.current)
    dirty = [j for j in range(SIZE) if old[j] != clean[j]]
    current = list(old)
    for j in dirty[: len(dirty) // 2]:
        current[j] = clean[j]
    first = str(keys[0])
    request = dict(
        old=old,
        clean=clean,
        current=current,
        queries=before[:1],
        query_ids=[first],
        clean_queries={first: targets[first]},
    )
    result = resolve(request, require_reference=True)
    answer = result["results"][0]
    require(
        answer["ids"] == truth[0].tolist() and answer["scores"] == values[0].tolist(),
        "Combined query and catalogue replay failed",
    )
    stale, old_scores = rank(before, live)
    different = np.any(stale != truth, axis=1)
    score_only = ~different & np.any(old_scores != values, axis=1)
    return Counter(
        histories=1,
        returned=returned,
        pairs=len(keys),
        changed=len(changed),
        ranking=int(different.sum()),
        scores_only=int(score_only.sum()),
        histories_with_rank_change=int(different.any()),
    )


# histories, returned rows, pairs, changed queries, different ranking, scores only,
# histories with at least one changed ranking. The two strata are disjoint.
EXPECTED = {
    "click": ((16, 41, 1664, 466, 99, 367, 13), (587, 1495, 61048, 14664, 2608, 12056, 514)),
    "retail": ((16, 121, 5384, 131, 76, 55, 12), (417, 1415, 140474, 2216, 1010, 1206, 358)),
}


if __name__ == "__main__":
    for name in ("click", "retail"):
        corpus = load(name)
        original = set(corpus.examples())
        groups = [Counter(), Counter()]
        for subject in sorted(set(corpus.owners)):
            groups[subject not in original].update(evaluate(name, subject))
        for scope, report in zip(
            ("original", "additional", "total"), [*groups, sum(groups, Counter())], strict=True
        ):
            print(name, scope, dict(report), flush=True)
        for group, target in zip(groups, EXPECTED[name], strict=True):
            require(tuple(group.values()) == target, f"Changed totals for {name}")
