import ssl
from unittest.mock import Mock
from urllib.error import HTTPError, URLError

import pytest

from scripts.fetch_bank77 import fetch


def error(code):
    return HTTPError("https://example.org/", code, "test", {}, None)


def test_retry_dataset_before_training(tmp_path):
    delays = []
    read = Mock(side_effect=[error(503), TimeoutError(), "done"])
    assert fetch(read, tmp_path, delays.append) == "done"
    assert delays == [3, 9]
    read = Mock(side_effect=error(429))
    with pytest.raises(HTTPError):
        fetch(read, tmp_path, delays.append)
    assert read.call_count == 4


@pytest.mark.parametrize(
    "problem", [ValueError("Bad download"), error(404), URLError(ssl.SSLCertVerificationError())]
)
def test_no_retry_changed_inputs(tmp_path, problem):
    read = Mock(side_effect=problem)
    with pytest.raises(type(problem)):
        fetch(read, tmp_path, lambda _: None)
    assert read.call_count == 1
