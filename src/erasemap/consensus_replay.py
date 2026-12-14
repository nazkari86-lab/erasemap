"""Show the replay and its limits. Raw feature vectors never leave this study."""

from dataclasses import asdict

from erasemap import consensus, consensus_grid
from erasemap.gap_audit import assess, matched_pairs

FIELDS = ("seed", "user", "first", "second", "source", "scope", "steps", "change")


def inspect_case(fields: dict[str, str]) -> dict[str, object]:
    grid = fields.get("seed") in tuple(map(str, consensus_grid.SEEDS))
    seeds = consensus_grid.SEEDS if grid else consensus.SEEDS
    options = (
        seeds,
        consensus.OWNERS,
        range(1, 9),
        range(1, 9),
        ("stale", "clean"),
        ("complete", "open"),
        ("2", "3") if grid else ("2",),
        ("0", "1"),
    )
    if set(fields) != set(FIELDS) or any(
        fields[k] not in tuple(map(str, v)) for k, v in zip(FIELDS, options, strict=True)
    ):
        raise ValueError("Unknown history or query format")
    seed, user, first, second = (int(fields[k]) for k in FIELDS[:4])
    pos = 64 * seeds.index(seed) + 8 * consensus.OWNERS.index(user) + first - 1
    case = (consensus_grid.records() if grid else consensus.records())[pos]
    n = 16 if grid else 8
    values = case["table"]
    clean, proxies = values[:n], values[n : 4 * n]
    methods = (consensus_grid.plans if grid else consensus.plans)(clean, proxies, case["meta"])
    column = (int(fields["steps"]) - 2) * 8 + second - 1
    candidate = values[column + (4 * n if fields["source"] == "stale" else 0)]
    complete = fields["scope"] == "complete"
    reports = []
    for k in ("common", *(name for name in methods if name != "common")):
        plan = methods[k]
        points, labels, _ = consensus.trace(
            plan, clean, candidate, 0 if fields["change"] == "1" else -1
        )
        matrix = [[r[i] for i in points] for r in clean]
        verdict = assess(labels, matrix, 1, complete=complete)
        # Robustness here is a separate counterfactual from the recorded pristine row.
        robust = consensus.guaranteed(plan, clean, candidate) if complete else None
        reports.append(
            dict(
                arm=k,
                points=points,
                pairs=matched_pairs(labels, matrix),
                observed=labels,
                matrix=matrix,
                robust=robust,
                **asdict(verdict),
            )
        )
    return dict(
        schema="erasemap.consensus.v1",
        fields=fields.copy(),
        rounded=grid,
        paths=n,
        arms=reports,
        bank=consensus_grid.BANK_HASH if grid else consensus.BANK_HASH,
    )
