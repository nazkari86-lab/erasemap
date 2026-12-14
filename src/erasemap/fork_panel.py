"""Compare a received aggregate or an intentional local fault to a fresh fit."""

from __future__ import annotations

from typing import Any

from erasemap.cohort_head import Head, fit
from erasemap.fork_audit import (
    DESIGNS,
    FAULTS,
    PRECISIONS,
    design,
    replies,
    rounded,
    score,
    states,
)
from erasemap.pair_archive import DELETIONS, Ring
from erasemap.pair_data import Dataset, custom, public
from erasemap.pair_replay import labels
from erasemap.reader_total import decode_total
from erasemap.ridge_state import Statistics

FIELDS = ("dataset", "excluded", "csv", "fault", "places", "packet", "digest")


def _candidate(
    data: Dataset, drop: Ring, params: dict[str, str], options: tuple[Statistics, ...]
) -> Statistics:
    mode = params["fault"]
    if mode == "packet":
        raw = params["packet"].encode("ascii")
        meta, actual = decode_total(raw, params["digest"])
        if (
            meta["ids"] != list(data.ids)
            or meta["drop"] != list(drop)
            or meta["dimensions"] != len(data.test[0]) - 1
            or meta["classes"] != data.classes
        ):
            raise ValueError("incompatible packet")
        return actual
    if params["packet"] or params["digest"] or mode not in FAULTS:
        raise ValueError("unexpected input")
    return options[FAULTS.index(mode)]


def _different(left: tuple[Head, ...], right: tuple[Head, ...], places: str) -> int:
    return sum(a != b for a, b in zip(rounded(left, places), rounded(right, places), strict=True))


def _compare(data: Dataset, expected: Head, actual: Head) -> dict[str, int]:
    a = labels(expected.scores(data.test))
    b = labels(actual.scores(data.test))
    return dict(
        changed=sum(x != y for x, y in zip(a, b, strict=True)),
        correct=sum(x == row[0] for x, row in zip(a, data.test, strict=True)),
        candidate_correct=sum(y == row[0] for y, row in zip(b, data.test, strict=True)),
    )


def inspect_case(fields: dict[str, str]) -> dict[str, Any]:
    if (
        set(fields) != set(FIELDS)
        or any(type(v) is not str for v in fields.values())
        or fields["places"] not in PRECISIONS
        or len(fields["excluded"]) > 16
        or len(fields["packet"]) > 40000
        or len(fields["digest"]) > 64
    ):
        raise ValueError("invalid request")
    name = fields["dataset"]
    if bool(fields["csv"]) != (name == "csv"):
        raise ValueError("missing or unexpected CSV")
    data = custom(fields["csv"]) if name == "csv" else public(name)
    drop = next(
        (g for g in DELETIONS if ",".join(str(data.ids[i]) for i in g) == fields["excluded"]), ()
    )
    if not drop:
        raise ValueError("unknown group")
    clean, full, shifted = states(data, drop)
    actual = _candidate(data, drop, fields, (clean, full, shifted))
    expected = fit(clean)
    served = fit(actual) if fields["fault"] == "packet" else expected
    keep = tuple(r for i, group in enumerate(data.train) if i not in drop for r in group)
    batch = keep[:32]
    update = data.block(batch)
    fresh = data.block(keep + batch)
    gone = data.block(tuple(r for i in drop for r in data.train[i]))
    fixed = full.combine(gone, subtract=True)
    if fixed != clean or fixed.combine(update) != fresh or fit(fixed.combine(update)) != fit(fresh):
        raise ValueError("repair failed")
    places = fields["places"]
    methods = {}
    observed = {}
    for kind in DESIGNS:
        plan = design(len(data.test[0]) - 1, data.classes, kind)
        ref = replies(clean, plan)
        candidate = replies(actual, plan)
        if kind == "D":
            observed = {m: _different(ref, candidate, m) for m in PRECISIONS}
        # Numeric accuracy concerns the state actually loaded. It is not a deletion verdict.
        quality = score(actual, rounded(candidate, places), plan)
        methods[kind] = dict(
            changed=_different(ref, candidate, places),
            passed=quality.passed,
            exact_size=quality.count_ok,
            error=quality.error,
            added=plan.blocks[0].count,
            energy=plan.energy,
            copies=len(plan.blocks),
        )
    same = clean == actual
    if same and any(observed.values()):
        raise ValueError("inconsistent continuation")
    return dict(
        schema="erasemap.fork.v1",
        fields={k: v for k, v in fields.items() if k not in ("csv", "packet", "digest")},
        retained=clean.count,
        loaded=actual.count,
        test=len(data.test),
        batch=len(batch),
        before=_compare(data, expected, served),
        after=_compare(data, fit(fresh), fit(actual.combine(update))),
        repaired=_compare(data, fit(fresh), fit(fixed.combine(update))),
        exact="MATCH" if same else "DIFFERENT",
        visible="DIFFERENT" if observed[places] else "INCONCLUSIVE",
        observed=observed,
        methods=methods,
    )
