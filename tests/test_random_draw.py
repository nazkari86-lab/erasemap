from hashlib import sha256

import pytest

from experiments.random_draw import POINTS, choose, rollback


def test_draw_targets_the_full_corpus():
    labels = [i % 77 for i in range(10003)]
    salt = "09" * 32
    for mode in ("single", "topics"):
        order = sorted(
            range(len(labels)),
            key=lambda i: sha256(f"random77/{salt}/13/{mode}/{i}".encode()).hexdigest(),
        )
        selected = choose(labels, salt, 13, mode)
        if mode == "single":
            assert selected == order[:1]
        else:
            assert selected == [next(j for j in order if labels[j] == k) for k in range(77)]
            assert any(i < 8000 for i in selected)
    with pytest.raises(ValueError):
        choose(labels, salt, 71, "other")


def test_rollback_is_before_first_exposure():
    batches = [[k] for k in range(628)]
    assert len(POINTS) == 20
    assert rollback(batches, {0, 500}) == (0, 0)
    assert rollback(batches, {31}) == (31, 0)
    assert rollback(batches, {32, 580}) == (32, 32)
    assert rollback(batches, {503}) == (503, 480)
    assert rollback(batches, {504}) == (504, 504)
    assert rollback(batches, {627}) == (627, 600)
    with pytest.raises(ValueError):
        rollback(batches, {0, 800})


def test_conditional_draw_requires_full_first_block():
    labels = [i % 77 for i in range(10003)]
    with pytest.raises(ValueError):
        choose(labels, "09" * 32, 13, "early")
    first = range(1970, 10003)
    drawn = choose(labels, "09" * 32, 13, "early", prefix=first)
    assert len(drawn) == 1 and drawn[0] in first
