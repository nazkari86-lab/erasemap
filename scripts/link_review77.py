"""Bind the stand-alone review packet to the original public draws and forecasts."""

import json
from pathlib import Path

from experiments.history_draw import D as HISTORY
from experiments.history_draw import draw
from experiments.prospective77 import D, cases
from scripts.review77 import digest, score, stable

PACKET = Path(__file__).resolve().parents[1] / "benchmark" / "review77"


def check():
    def published(path, column):
        return [pair[column] for pair in json.loads((path / "forecast.json").read_bytes())]

    encoded = stable([dict(id=f"{i:03}", **row) for i, row in enumerate(cases() + list(draw()), 1)])
    forecasts = published(D, 1) + published(HISTORY, 0)
    answers = stable(
        dict(
            input=digest(encoded),
            plans=[dict(id=f"{i:03}", plan=p) for i, p in enumerate(forecasts, 1)],
        )
    )
    if (
        encoded != (PACKET / "cases.json").read_bytes()
        or answers != (PACKET / "plans.json").read_bytes()
    ):
        raise ValueError("Review inputs differ from signed draws or saved forecasts")
    result = score(encoded, answers, digest(encoded), digest(answers))
    if result != json.loads((PACKET / "report.json").read_bytes()):
        raise ValueError("Review result changed")
    print({k: v for k, v in result.items() if k != "records"})


if __name__ == "__main__":
    check()
