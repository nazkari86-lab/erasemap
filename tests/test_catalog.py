import random

import pytest

from erasemap.catalog import minimum, top, trial, witness
from scripts.verify_mixed_oracle import minimum as brute


def test_partial_return():
    x, y = (3, 0, 2), (0, 3, 2)
    assert minimum(x, y, 1) == (0, 2, 1)
    assert witness(x, y, 1, 2) == [0]
    with pytest.raises(ValueError):
        minimum(x, (), 1)
    with pytest.raises(ValueError):
        trial("click", True)


def test_minimum_with_ties():
    rng = random.Random(909)
    for n in range(1, 10):
        for _ in range(20):
            k = rng.randint(1, n)
            q = tuple(rng.randrange(5) for _ in range(n * 2))
            x, y = q[:n], q[n:]
            expected = brute(x, y, k)
            assert minimum(x, y, k) == expected
            for i, cost in enumerate(expected):
                ids = witness(x, y, k, i)
                if ids is None:
                    assert cost is None
                else:
                    assert len(set(ids)) == cost
                    assert i in top(tuple(y[j] if j in ids else x[j] for j in range(n)), k)


def test_reference_history():
    r = trial("retail", 317).report
    assert r["returned"] == 3
    assert r["clean_hash"] == r["repaired_hash"] != r["old_hash"]
    assert r["case"]["target"] is None


def test_platform_replay_does_not_hide_catalogue_or_reference_drift():
    import json
    from copy import deepcopy
    from pathlib import Path

    from experiments.run_catalog import verify_portable

    saved = json.loads(Path("benchmark/results/catalog-v1.json").read_bytes())
    local = deepcopy(saved)
    row = local["results"]["click"]["rows"][0]
    row["model"] = "b" * 64
    verify_portable(local, saved)
    row["case"]["mixed"][0] = 99999
    with pytest.raises(ValueError, match="ranking"):
        verify_portable(local, saved)
    saved["results"]["click"]["rows"][0]["model"] = "f" * 64
    with pytest.raises(ValueError, match="fingerprint"):
        verify_portable(local, saved)
