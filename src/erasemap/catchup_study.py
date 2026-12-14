"""Authenticated recovery of today's ensemble and optimizer from older releases."""

from __future__ import annotations

from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from erasemap.catchup import Catchup
from erasemap.continuation import differences
from erasemap.neural_state import SEEDS, classify, steps
from erasemap.release_journal import POLICY, Journal, batches
from erasemap.resilient_replay import Resilient
from erasemap.stream_archive import Unverified
from erasemap.stream_data import load_data
from erasemap.stream_study import Reference, _refit

SCHEMA = "erasemap.catchup.v1"


def run_catchup(
    name: str, seed: int, start: int, reference: Reference | None = None
) -> dict[str, Any]:
    if type(seed) is not int or seed not in SEEDS:
        raise ValueError("Unknown initialization")
    data = load_data(name)
    requests = data.events(start)
    labels = tuple(y for y, _ in data.test)
    chain = Resilient(data, seed, POLICY)
    published = [chain.advance()]
    rounds = []
    with TemporaryDirectory(prefix="erasemap-catchup-") as temp:
        journal = Journal(Path(temp) / "publisher.db", data, seed)
        original = journal.initialize(chain.signer.public_key())
        anchor = journal.publish(original, published[0])
        old_outputs = [journal.predict(anchor, 0, published[0].state)]
        rolled = replace(journal, path=Path(temp) / "restored.db")
        for t, owner in enumerate(requests, 1):
            # All publisher connections closed. Copy the prior SQLite image before publishing.
            rolled.path.write_bytes(journal.path.read_bytes())
            previous = anchor
            current = chain.advance(published[-1].archive, owner)
            anchor = journal.publish(previous, current, owner)
            try:
                rolled.predict(anchor, t - 1, published[-1].state)
            except Unverified:
                rejected = True
            else:
                raise ValueError("Journal rollback allowed")
            # Positive control: reverting the independent pin defeats the freshness check.
            control = rolled.predict(previous, t - 1, published[-1].state)
            if control != old_outputs[-1]:
                raise ValueError("Old trust base failed the positive control")

            deleted = requests[:t]
            active = batches(data, deleted)
            truth = _refit(data, seed, active)
            targets = classify(tuple(m.predict(data.test) for m in truth))
            if current.state != truth or journal.predict(anchor, t, current.state) != targets:
                raise ValueError("Publishing differs from clean training")
            info = dict(
                dataset=name, seed=seed, start=start, round=t, deleted=list(deleted),
                training_rows=sum(len(data.parts[k]) for k in active),
                steps=sum(steps(len(data.parts[k])) for k in active),
                correct=len(labels) - differences(labels, targets),
                labels_sha256=sha256(bytes(targets)).hexdigest(),
            )
            if reference:
                reference(info, truth)
            pool = Catchup(journal, anchor, {j: old.archive for j, old in enumerate(published)})
            if not pool.diminishing_returns() or pool.plans[()].work != info["steps"]:
                raise ValueError("Unexpected subset costs")
            records = []
            for j, old in enumerate(published):
                try:
                    journal.predict(anchor, j, old.state)
                except Unverified:
                    blocked = True
                else:
                    raise ValueError("Stale release allowed")
                plan = pool.plans[j,]
                recovered = pool.replay(plan)
                comparison = journal.predict(anchor, t, recovered)
                if recovered != truth or comparison != targets:
                    raise ValueError("Incorrect single-source recovery")
                records.append(dict(
                    source=j, stale_rows=sum(
                        len(data.parts[b]) for path in old.routes for b in path if b[0] in deleted
                    ),
                    missing_rows=sum(
                        len(data.parts[b]) for b in active if all(b not in p for p in old.routes)
                    ),
                    changes=differences(old_outputs[j], targets),
                    steps=plan.work, replay_steps=sum(p.work for p in published[j+1:])+current.work,
                    payload_bytes=sum(map(len, old.archive.files.values())),
                    prefixes=list(plan.start), rejected=blocked, exact=recovered == truth,
                    remaining_changes=differences(comparison, targets),
                ))
            best = pool.best(len(published))
            combined = pool.replay(best)
            if combined != truth or journal.predict(anchor, t, combined) != targets:
                raise ValueError("Incorrect combined recovery")
            two = pool.best(2)
            one = pool.best(1)
            if two != best and pool.replay(two) != truth:
                raise ValueError("Incorrect two-archive recovery")
            rounds.append(dict(
                **info, sources=records, best_single=one.work, best_two=two.work,
                pooled=best.work, selected=list(best.sources), origins=list(best.origins),
                prefixes=list(best.start), pooled_exact=combined == truth,
                subsets=len(pool.plans), diminishing_returns=True,
                journal_rollback_rejected=rejected, old_pin_admitted_old_state=True,
            ))
            old_outputs.append(targets)
            published.append(current)
    return dict(
        schema=SCHEMA, dataset=name, seed=seed, start=start, dataset_sha256=data.digest,
        test_rows=len(labels), rounds=rounds,
    )
