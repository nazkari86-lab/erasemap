"""Local reconstruction exercise. Archive construction and reference refits are separate."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import sha256
from math import isfinite
from struct import Struct

from erasemap.cohort_head import Head, fit
from erasemap.pair_archive import DELETIONS, Edge, Ring, Terms, edges, plan, rankings, restore
from erasemap.pair_data import Dataset, custom, public
from erasemap.proof_bundle import canonical_json
from erasemap.ridge_state import Matrix, Rows, Statistics, gap

FIELDS = ("dataset", "excluded", "loss", "fault", "policy", "csv")
DUPLICATES = tuple((j, j + 1) for j in (0, 2, 4, 6) for _ in range(2))


@dataclass(frozen=True)
class Inventory:
    links: tuple[Edge, ...]
    counts: Ring
    hashes: tuple[str, ...]
    block_hashes: tuple[str, ...]
    dimensions: int
    classes: int
    expected: str


@dataclass(frozen=True)
class Receipt:
    raw: Terms
    files: Terms
    nominal: int
    worst: int
    read: int


def _hash(slot: int, edge: Edge, blob: bytes) -> str:
    return sha256(bytes((slot, *edge)) + blob).hexdigest()


def pack(
    data: Dataset, links: tuple[Edge, ...], expected: str
) -> tuple[Inventory, tuple[bytes, ...]]:
    blocks = [data.block(r) for r in data.train]
    blobs = []
    hashes = []
    for slot, (i, j) in enumerate(links):
        values = blocks[i].combine(blocks[j]).values
        fmt = Struct(">" + str(len(values[0])) + "q")
        blob = b"".join(fmt.pack(*row) for row in values)
        blobs.append(blob)
        hashes.append(_hash(slot, (i, j), blob))
    return (
        Inventory(
            links,
            data.counts,
            tuple(hashes),
            tuple(sha256(canonical_json(x)).hexdigest() for x in data.train),
            len(data.test[0]) - 1,
            data.classes,
            expected,
        ),
        tuple(blobs),
    )


def _duplicate(drop: Ring, lost: int, counts: Ring) -> tuple[Terms, Terms, int]:
    files = []
    raw = []
    for i in range(0, 8, 2):
        keep = [j for j in (i, i + 1) if j not in drop]
        if len(keep) == 2:
            files.append((i + int(lost == i), 1))
        elif keep:
            raw.append((keep[0], 1))
    return tuple(files), tuple(raw), sum(counts[j] for j, _ in raw)


def recover(
    inv: Inventory,
    blobs: dict[int, bytes],
    rows: dict[int, Rows],
    order: Ring,
    drop: Ring,
    lost: int,
) -> tuple[Statistics, Receipt]:
    if drop not in DELETIONS or type(lost) is not int or lost not in range(-1, 8):
        raise ValueError("Unsupported archive case")
    if inv.links not in (edges(order), DUPLICATES):
        raise ValueError("Unexpected layout")
    d = inv.dimensions + 1

    def read(slot: int) -> Statistics:
        link = inv.links[slot]
        if slot == lost or any(i in drop for i in link):
            raise ValueError("Disallowed summary")
        blob = blobs.get(slot)
        fmt = Struct(">" + str(d + inv.classes) + "q")
        if blob is None or len(blob) != fmt.size * d or _hash(slot, link, blob) != inv.hashes[slot]:
            raise ValueError("Summary missing or changed")
        return Statistics(tuple(fmt.iter_unpack(blob)))

    def raw(i: int) -> Statistics:
        if i in drop:
            raise ValueError("Removed owner")
        if i not in rows or sha256(canonical_json(rows[i])).hexdigest() != inv.block_hashes[i]:
            raise ValueError("Permitted rows missing or changed")
        return Statistics.from_rows(rows[i], inv.dimensions, inv.classes)

    if inv.links == DUPLICATES:
        files, owners, cost = _duplicate(drop, lost, inv.counts)
        groups = [read(i) for i, _ in files] + [raw(i) for i, _ in owners]
        state = groups[0]
        for other in groups[1:]:
            state = state.combine(other)
        receipt = Receipt(owners, files, cost, cost, cost)
    else:
        schedule = plan(order, drop, lost, inv.counts)
        state = restore(schedule, inv.counts, read, raw)
        plans = [plan(order, drop, i, inv.counts).cost for i in range(-1, 8)]
        receipt = Receipt(schedule.raw, schedule.files, plans[0], max(plans[1:]), schedule.cost)
    if state.digest != inv.expected:
        raise ValueError("Recovered state differs from trusted target")
    return state, receipt


def labels(scores: Matrix) -> tuple[int, ...]:
    return tuple(s.index(max(s)) + 1 for s in scores)


def comparison(expected: Matrix, actual: Matrix) -> dict[str, object]:
    a, b = labels(expected), labels(actual)
    changed = [i for i, (x, y) in enumerate(zip(a, b, strict=True)) if x != y]
    delta = gap(expected, actual)
    if not isfinite(delta):
        raise ValueError("Invalid comparison")
    return dict(
        changed=len(changed), max_gap=delta, examples=[[i + 1, a[i], b[i]] for i in changed[:5]]
    )


def inspect_case(fields: dict[str, str]) -> dict[str, object]:
    if (
        set(fields) != set(FIELDS)
        or fields["fault"] not in ("old", "hidden", "normalizer", "head")
        or fields["policy"] not in ("cycle", "duplicate", "balanced")
        or fields["loss"] not in tuple(map(str, range(9)))
        or len(fields["excluded"]) > 16
    ):
        raise ValueError("Unsupported recovery setting")
    name = fields["dataset"]
    if (name == "csv") != bool(fields["csv"]):
        raise ValueError("Missing or unexpected input")
    data = custom(fields["csv"]) if name == "csv" else public(name)
    drop = next(
        (g for g in DELETIONS if ",".join(str(data.ids[i]) for i in g) == fields["excluded"]), ()
    )
    if not drop:
        raise ValueError("Unknown group")
    lost = int(fields["loss"]) - 1
    if fields["policy"] == "balanced":
        worst, nominal, order = min(
            rankings(data.counts), key=lambda item: (item[0] + item[1], item)
        )
    else:
        worst, nominal, order = min(rankings(data.counts))
    duplicate = fields["policy"] == "duplicate"
    links = DUPLICATES if duplicate else edges(order)
    batches = {i: block for i, block in enumerate(data.train) if i not in drop}
    keep = tuple(row for block in batches.values() for row in block)
    original = data.block(tuple(row for block in data.train for row in block))
    correct = data.block(keep)
    inventory, archive = pack(data, links, correct.digest)
    allowed = {
        j: blob
        for j, blob in enumerate(archive)
        if j != lost and not set(links[j]).intersection(drop)
    }
    restored, receipt = recover(inventory, allowed, batches, order, drop, lost)
    old, reference, new = map(fit, (original, correct, restored))
    candidate = {
        "old": old,
        "hidden": reference.represent(old),
        "normalizer": Head(old.center, old.scale, reference.weights),
        "head": Head(reference.center, reference.scale, old.weights),
    }[fields["fault"]]
    targets = reference.scores(data.test)
    check = labels(targets)
    batch = data.block(keep[:32])
    expected = fit(correct.combine(batch)).scores(data.test)
    continued = fit(original.combine(batch)).scores(data.test)
    repaired = fit(restored.combine(batch)).scores(data.test)
    actual = new.scores(data.test)
    if new != reference or actual != targets or repaired != expected:
        raise ValueError("Model check failed")
    return dict(
        schema="erasemap.pair-recovery.v1",
        fields={k: v for k, v in fields.items() if k != "csv"},
        people=data.ids,
        counts=data.counts,
        training=original.count,
        retained=correct.count,
        control=len(check),
        accuracy=sum(y == r[0] for y, r in zip(check, data.test, strict=True)),
        slots=[[data.ids[u], data.ids[v]] for u, v in links],
        normalized=candidate.center == reference.center and candidate.scale == reference.scale,
        head_equal=candidate.weights == reference.weights,
        batch=batch.count,
        before=comparison(targets, candidate.scores(data.test)),
        after=comparison(targets, actual),
        continued=comparison(expected, continued),
        repaired=comparison(expected, repaired),
        equal=restored == correct,
        receipt=asdict(receipt),
        size=sum(map(len, archive)),
        omitted=8 - len(allowed),
        aggregate=[22 * original.count] * 2 if duplicate else [nominal, worst],
        reference_cost=22 * original.count,
        duplicate_cost=_duplicate(drop, lost, data.counts)[2],
    )
