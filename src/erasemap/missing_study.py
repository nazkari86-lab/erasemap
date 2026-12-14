"""Exhaustive metadata study, with actual clean refits and selected recovery trials."""

from __future__ import annotations

import json
from dataclasses import dataclass
from hashlib import sha256
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from erasemap.missing_replay import Catalog, Option, execute, export, state_bytes
from erasemap.neural_replay import Ensemble
from erasemap.neural_state import SEEDS, classify, steps
from erasemap.release_journal import batches
from erasemap.restricted_replay import Reads
from erasemap.restricted_study import Published
from erasemap.stream_data import ROUNDS, Data, Route, load_data
from erasemap.stream_study import Reference, _refit


@dataclass(frozen=True)
class Study:
    data: Data
    publisher: Published
    catalog: Catalog
    truth: Ensemble

    @classmethod
    def current(cls, data: Data, pub: Published, target: int) -> Study:
        history = pub.journal.read(pub.pin)
        if target != history.current.turn:
            raise ValueError("Unexpected target")
        truth = _refit(data, history.seed, batches(data, history.current.deleted))
        history.check(truth, target)
        store = pub.export(pub.store.root.parent / f"target-{target}", data)
        return cls(data, pub, Catalog(history, store), truth)

    def check(self, start: int, reference: Reference) -> None:
        h = self.catalog.history
        labels = tuple(y for y, _ in self.data.test)
        preds = classify(tuple(m.predict(self.data.test) for m in self.truth))
        reference(dict(
            dataset=self.data.name, seed=h.seed, start=start, round=h.current.turn,
            deleted=list(h.current.deleted),
            training_rows=sum(v.count for v in self.catalog.store.rows.values()),
            steps=sum(steps(v.count) for v in self.catalog.store.rows.values()),
            correct=sum(x == y for x, y in zip(labels, preds, strict=True)),
            labels_sha256=sha256(bytes(preds)).hexdigest(),
        ), self.truth)

    def trial(self, missing: Route, limit: int, folder: Path) -> dict[str, Any]:
        plan = self.catalog.choose(missing, limit)
        token = export(self.catalog, self.publisher.journal.path, folder, missing, limit)
        actual = execute(folder, token)
        if actual.plan != plan:
            raise ValueError("Planner and reader disagree")
        if plan is None:
            if actual.state is not None or actual.meter != Reads():
                raise ValueError("Unexpected work for an unreachable target")
        elif (actual.state is None or state_bytes(actual.state) != state_bytes(self.truth)
              or set(actual.meter.blocks).intersection(missing)
              or any(b[0] in self.catalog.history.current.deleted for b in actual.meter.blocks)):
            raise ValueError("Wrong recovery or unauthorized input")
        return dict(
            missing=[list(b) for b in missing], limit=limit, status="exact" if plan else "refused",
            versions=list(plan.releases) if plan else [],
            pieces=[list(p) for p in plan.pieces] if plan else [],
            blocks=[list(b) for b in actual.meter.blocks],
            steps=plan.work if plan else 0, data_bytes=actual.meter.block_bytes,
            model_bytes=actual.meter.state_bytes,
        )


def score(plan: Option | None) -> int | None:
    return plan.work if plan is not None else None


def evaluate(catalog: Catalog, missing: Route) -> list[int | None]:
    return [score(catalog.choose(missing, 1, latest=True)),
            *(score(catalog.choose(missing, limit)) for limit in (1, min(2, catalog.turn),
                                                                  catalog.turn))]


def census(catalog: Catalog) -> tuple[list[dict[str, Any]], Route, Route]:
    groups = []
    best: tuple[int, int] = (-1, -1)
    witness: Route = ()
    impossible: Route = ()
    for k in range(3):
        rows = []
        counts = [0] * 4
        cost = [0] * 4
        for lost in combinations(catalog.blocks, k):
            values = evaluate(catalog, lost)
            last, one, two, full = values
            if (full is not None) != (two is not None):
                raise ValueError("Two missing blocks require at most two sources for feasibility")
            if full is None and k == 1 and not impossible:
                impossible = lost
            rank = (k, 2 if one is None else int(last is None))
            if two is not None and rank > best:
                best, witness = rank, lost
            for i, value in enumerate(values):
                if value is not None:
                    counts[i] += 1
                    cost[i] += value
            rows.append([lost, *values])
        groups.append(dict(
            k=k, cases=len(rows), latest=counts[0], single=counts[1], pair=counts[2],
            all=counts[3], single_steps=cost[1], pair_steps=cost[2], all_steps=cost[3],
            digest=sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest(),
        ))
    return groups, witness, impossible


def series(name: str, seed: int, start: int, reference: Reference) -> list[dict[str, Any]]:
    data = load_data(name)
    cases = []
    with TemporaryDirectory(prefix="erasemap-loss-") as tmp:
        root = Path(tmp)
        pub = Published.prepare(root, data, seed)
        for t, owner in enumerate(data.events(start), 1):
            pub.advance(owner)
            case = Study.current(data, pub, t)
            case.check(start, reference)
            groups, success, refusal = census(case.catalog)
            tests = [case.trial(success, min(2, t), root / f"allow-{t}")]
            if tests[0]["status"] != "exact":
                raise ValueError("Missed reachable state")
            if refusal:
                tests.append(case.trial(refusal, t, root / f"deny-{t}"))
                if tests[-1]["status"] != "refused":
                    raise ValueError("Unexpected success")
            cases.append(dict(dataset=name, seed=seed, start=start, target=t,
                              groups=groups, tests=tests))
    return cases


def prepare(root: Path, name: str, seed: int, start: int, target: int) -> Study:
    if (type(seed) is not int or seed not in SEEDS or type(target) is not int
            or target not in range(1, ROUNDS + 1)):
        raise ValueError("Unexpected recovery request")
    data = load_data(name)
    pub = Published.prepare(root, data, seed)
    for owner in data.events(start)[:target]:
        pub.advance(owner)
    return Study.current(data, pub, target)


def panel_trial(name: str, start: int, first: str, second: str) -> dict[str, Any]:
    """Real replay on two public schedules, with separately selectable missing inputs."""
    data = load_data(name)
    active = batches(data, data.events(start))
    ids = {f"{a}-{b}": (a, b) for a, b in active}
    if not ((first in ("example", "unreachable") and second == "")
            or (first in ids and second in {"", *ids} and first != second)):
        raise ValueError("Invalid lost training blocks")
    with TemporaryDirectory(prefix="erasemap-panel-loss-") as tmp:
        root = Path(tmp)
        case = prepare(root, name, 17, start, ROUNDS)
        groups, good, bad = census(case.catalog)
        if first in ("example", "unreachable"):
            lost = good if first == "example" else bad
        else:
            lost = tuple(ids[key] for key in (first, second) if key)
        if not lost:
            raise ValueError("No witness available")
        runs = [case.trial(lost, limit, root / str(limit)) for limit in (1, 2, ROUNDS)]
        return dict(
            dataset=name, seed=17, start=start, target=ROUNDS, deleted=list(data.events(start)),
            available=[list(b) for b in sorted(active)], trials=runs, group=groups[len(lost)],
            latest=score(case.catalog.choose(lost, 1, latest=True)),
        )
