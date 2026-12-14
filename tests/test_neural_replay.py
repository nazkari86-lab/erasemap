from __future__ import annotations

import gzip
import json
from itertools import combinations
from math import isclose

import pytest

from erasemap.checkpoint_placement import evaluate, optimize, profiles
from erasemap.continuation import TRAIN
from erasemap.neural_replay import (
    Archive,
    NeuralStudy,
    fresh,
    inspect_state,
    recover,
)
from erasemap.neural_state import (
    MOMENTUM,
    RATE,
    SHARDS,
    SIZE,
    Network,
    check_fork,
    classify,
    distance,
    gradient,
)
from erasemap.training_audit import joint
from experiments.run_continuation import BASE, compare, read_json
from experiments.run_neural_replay import ORACLE, check_reference, verify_case


def test_placement_matches_exhaustive_variable_sized_parts() -> None:
    group = ((3, 8, 9, 4), (2, 7, 11), (5,))
    cost = {3: 2, 8: 5, 9: 4, 4: 10, 2: 1, 7: 1, 11: 1, 5: 8}
    requests = [(4, 8), (5, 3), (11, 9), (11,), (7,), (4,), (8, 4, 9), (4, 3)]
    workload = profiles(group, cost, requests)
    keys = [(s, k) for s, g in enumerate(group) for k in range(1, len(g))]

    def direct(layout):
        total = 0
        for req in requests:
            for s, people in enumerate(group):
                if not set(people).intersection(req):
                    continue
                first = next(i for i, p in enumerate(people) if p in req)
                start = max((k for i, k in layout if i == s and k <= first), default=0)
                total += sum(cost[p] for p in people[start:] if p not in req)
        return total

    a = optimize(workload, robust=True)
    b = optimize(workload, robust=False)
    for k in range(len(keys) + 1):
        possible = []
        for layout in combinations(keys, k):
            nominal = direct(layout)
            worst = max((direct(set(layout) - {key}) for key in layout), default=nominal)
            plan = evaluate(workload, layout)
            assert (plan.nominal, plan.worst) == (nominal, worst)
            possible.append((worst, nominal, layout))
        assert (a[k].worst, a[k].nominal, a[k].layout) == min(possible)
        assert (b[k].nominal, b[k].layout) == min((v, t) for _, v, t in possible)


def test_reject_invalid_requests() -> None:
    for req in ([], [()], [(-1,)], [(1, 1)], [(True,)]):
        with pytest.raises(ValueError):
            profiles(((1, 2),), {1: 1, 2: 3}, req)
    with pytest.raises(ValueError):
        profiles(((1, 2), (2, 3)), {1: 1, 2: 2, 3: 3}, [(1,)])
    with pytest.raises(ValueError):
        optimize((), robust=True)
    table = profiles(((1, 2),), {1: 1, 2: 3}, [(1,)])
    for layout in (((0, 2),), ((0, 0),), ((0, 1), (0, 1))):
        with pytest.raises(ValueError):
            evaluate(table, layout)


def test_step_with_zero_gradient_probes_each_buffer() -> None:
    model = Network.initialize(17, 0)
    shifted = Network(model.weights, (1.0,) + (0.0,) * (SIZE - 1))
    assert isclose(check_fork(model, shifted), RATE * MOMENTUM)
    all_models = (model,) * SHARDS
    candidate = (*all_models[:-1], shifted)
    assert inspect_state(all_models, candidate, (0, 1, 2))["status"] == "UNVERIFIED"
    assert inspect_state(all_models, candidate, (0, 1, 2, 3))["changed"] == [3]
    assert inspect_state(all_models, candidate, ())["status"] == "UNVERIFIED"
    for bad in [(0, 0), (-1,), (True,), (4,)]:
        with pytest.raises(ValueError):
            inspect_state(all_models, candidate, bad)
    with pytest.raises(ValueError):
        Network(model.weights, (float("nan"),) * SIZE)
    with pytest.raises(ValueError):
        Network.initialize(17, SHARDS)
    with pytest.raises(ValueError):
        gradient(model.weights, ())
    with pytest.raises(ValueError):
        classify(())
    with pytest.raises(ValueError):
        distance((0.0,), (float("inf"),))


def test_missing_corrupted_and_swapped_checkpoints() -> None:
    study = NeuralStudy(17)
    records = {k: r[:9] for k, r in study.people.items()}
    archive = Archive.build(17, records)
    kept = {k: v for k, v in records.items() if k not in (TRAIN[12], TRAIN[13])}
    entries = dict(archive.entries)
    entries.pop((0, 3))
    entries[0, 2] = entries[0, 4]
    entries[1, 3] = entries[2, 3]
    inventory = dict(archive.inventory)
    inventory[1, 3] = inventory[2, 3]  # also misbound in the inventory
    result, trace = recover(17, kept, Archive(entries, inventory))
    assert trace[0]["fallbacks"] == 2 and trace[1]["fallbacks"] == 1
    assert result == fresh(17, kept)
    assert recover(41, kept, archive)[0] == fresh(41, kept)
    assert recover(17, kept, Archive({}, {}))[0] == fresh(17, kept)


def test_single_torch_reference_and_latent_case() -> None:
    study = NeuralStudy(17)
    reference = json.loads(gzip.decompress(ORACLE.read_bytes()))["cases"][1]
    params = {}
    report = study.run(3, 1, reference=params)
    compare(read_json(BASE / "results/har-mlp-v1.json")["cases"][5], report)
    assert report["results"]["stale"]["after"] == 0
    assert report["results"]["stale"]["all_probes"]["changed"] == [1]
    assert report["results"]["stale"]["single_probe"]["status"] == "UNVERIFIED"
    assert report["results"]["reset"]["after"] > 0
    verify_case(report)
    assert check_reference(params, reference) < 1e-8
    reference["clean"]["velocity"][0] += 0.1
    with pytest.raises(ValueError):
        check_reference(params, reference)
    reference["clean"]["velocity"][0] = True
    with pytest.raises(ValueError):
        check_reference(params, reference)
    with pytest.raises(ValueError):
        study.run(3, 1, recovered=study.people)


def test_report_on_one_lost_copy() -> None:
    result = joint(22, 1, 17, 8, True)
    assert result["schema"] == "erasemap.joint.v1"
    neural = result["neural"]
    assert neural["training_rows"] == result["rows"]["retained"]
    assert neural["passed"]
    policies = neural["placement"]["policies"]
    assert policies["robust"]["steps"] == 48
    assert policies["nominal"]["steps"] == 24
    assert policies["robust"]["worst_total"] < policies["nominal"]["worst_total"]
    assert neural["work"]["replay"] == 24
    with pytest.raises(ValueError):
        joint(22, 1, 17, 17, False)
