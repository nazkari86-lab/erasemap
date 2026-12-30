"""CPU tests run with the text extra. Ordinary CI also verifies the archive without torch."""

import pytest


def test_offset_tensor_gets_own_zero_offset_storage():
    torch = pytest.importorskip("torch")
    from scripts.large_inputs import materialize

    raw = torch.arange(32 * 32 + 14, dtype=torch.float32)[14:].view(32, 32)
    assert raw.data_ptr() % 64 == 56
    fixed = materialize(raw)
    assert fixed.storage_offset() == 0 and fixed.data_ptr() % 64 == 0
    assert torch.equal(raw, fixed)
    fixed.fill_(0.0)
    assert raw[0, 0].item() == 14


def test_aligned_tensor_is_not_aliased_either():
    torch = pytest.importorskip("torch")
    from scripts.large_inputs import materialize

    raw = torch.arange(100, dtype=torch.float32).view(10, 10).T
    fixed = materialize(raw)
    assert fixed.is_contiguous() and fixed.data_ptr() != raw.data_ptr() and torch.equal(raw, fixed)
