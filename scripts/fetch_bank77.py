"""Retry only transient input failures, before opening an experiment's output."""

import ssl
import time
from pathlib import Path
from urllib.error import HTTPError, URLError


def fetch(reader, folder, sleep=time.sleep):
    for delay in (3, 9, 27, None):
        try:
            return reader(folder, True)
        except (URLError, TimeoutError, ConnectionError) as exc:
            if isinstance(getattr(exc, "reason", None), ssl.SSLCertVerificationError):
                raise
            if delay is None or (
                isinstance(exc, HTTPError) and exc.code not in (408, 429, 500, 502, 503, 504)
            ):
                raise
            print(f"Transient input error. Retrying in {delay}s.", flush=True)
            sleep(delay)


if __name__ == "__main__":
    from experiments.bank77 import get_original

    names, train, test = fetch(get_original, Path.home() / ".cache/erasemap/polyai")
    print(f"Verified {len(names)} topics, {len(train)} training rows, {len(test)} test rows.")
