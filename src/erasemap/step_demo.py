"""One local response from a simulated training scheduler for an open-data replay."""

from __future__ import annotations

import secrets
from dataclasses import dataclass, replace
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from erasemap.adaptive_labels import Router
from erasemap.label_policy import BUDGETS
from erasemap.neighbour_audit import Neighbours
from erasemap.proof_bundle import commitment
from erasemap.step_marker import conflicts_for
from erasemap.step_witness import Check, Receipt, Scheduler, audit, context_for

FIELDS = ("revision", "source", "index", "budget", "criterion", "service", "change")


@dataclass
class Example:
    revision: str
    binding: str
    clean: list[list[int]]
    extra: list[list[int]]
    stale: list[list[int]]
    shadows: list[list[int]]
    orders: dict[str, list[int]]
    neighbours: Neighbours | None = None

    @classmethod
    def from_trial(cls, report: dict[str, Any]) -> Example:
        d = report["design"]
        return cls(
            secrets.token_hex(16),
            commitment(
                (
                    d["dataset"],
                    d["owner"],
                    d["seed"],
                    report["policy"]["arms"],
                    d.pop("probe_digest"),
                )
            ),
            d["clean"],
            d["routes"]["extra"],
            d["stale"],
            d.pop("shadows"),
            d["orders"],
            d.pop("neighbours"),
        )

    def inspect(self, fields: dict[str, str]) -> dict[str, object]:
        fields = fields.copy()
        mode = fields.pop("mode", "original")
        n = len(self.clean)
        if (
            set(fields) != set(FIELDS)
            or mode not in ("original", "expanded", "pairs")
            or (mode != "original" and fields["criterion"] != "robust")
            or fields["revision"] != self.revision
            or fields["index"] not in {str(i) for i in range(n)}
            or fields["source"] not in ("clean", "old", "two")
            or fields["budget"] not in set(map(str, BUDGETS))
            or fields["criterion"] not in ("outside", "robust")
            or fields["service"] not in ("ok", "broken", "missing")
            or fields["change"] not in (("0", "1") if fields["criterion"] == "robust" else ("0",))
        ):
            raise ValueError("Invalid selection")
        i = int(fields["index"])
        b = int(fields["budget"])
        source = fields["source"]
        t = int(fields["criterion"] == "robust")
        menu = self.clean + self.extra
        j = n + i if source == "two" else i
        prefix = self.orders["shadow3" if t else "shadow"][:2]
        original = Router(menu, self.shadows, 6, prefix, t)
        plan = original
        first = prefix[0]
        binding = self.binding
        row = self.stale[i] if source == "old" else menu[j]
        neighbours = self.neighbours
        if mode != "original":
            if neighbours is None:
                raise ValueError("Missing comparison")
            plan = neighbours.plan(mode)
            row = neighbours.stale[i] if source == "old" else neighbours.clean[j]
            first = 3 * neighbours.order[0] if mode == "pairs" else plan.prefix[0]
            binding = commitment((self.binding, neighbours.binding, neighbours.order, mode))
        event = secrets.token_hex(16)
        context = context_for(plan, event, binding, b)
        key = Ed25519PrivateKey.generate()
        schedule = Scheduler(key, context, len(menu), j)

        def answer(q: Check) -> Receipt | None:
            if fields["service"] == "missing":
                return None
            result = schedule.answer(q)
            if fields["service"] == "broken":
                return replace(result, matches=not result.matches)
            return result

        def predict(k: int) -> int:
            return (row[k] + int(k == first and fields["change"] == "1")) % 6

        out = audit(plan, predict, b, context, key.public_key(), answer)
        out.update(
            event=event,
            policy_binding=binding,
            mode=mode,
            service=fields["service"],
            source=source,
            budget=b,
            tolerance=t,
            changed=fields["change"] == "1",
        )
        # Aggregate counterfactuals are separate from the observed signed answer.
        d = conflicts_for(original, self.stale * 2, b)[:n]
        out["comparison"] = dict(
            arms=n,
            none=sum(not js for _, js in d),
            length=sum(all(p >= n for p in js) for _, js in d),
            journal=sum(k not in js for k, js in d),
        )
        if t and neighbours is not None and out["status"] != "UNVERIFIED":
            summary = neighbours.compare(b)
            summary["original"] = out["comparison"]["journal"]
            out["strategies"] = summary
            if mode == "pairs":
                out["comparison"].update(
                    journal=summary["pairs"], none=summary["without"], length=summary["steps"]
                )
            if mode == "expanded":
                e = conflicts_for(plan, neighbours.stale * 2, b)[:n]
                out["comparison"].update(
                    journal=summary["expanded"],
                    none=sum(not js for _, js in e),
                    length=sum(all(p >= n for p in js) for _, js in e),
                )
        if out["status"] == "UNVERIFIED":
            out.pop("comparison")
        return out
