"""One local response from a simulated training scheduler for an open-data replay."""

from __future__ import annotations

import secrets
from dataclasses import dataclass, replace
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from erasemap.adaptive_labels import Router
from erasemap.label_policy import BUDGETS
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
        )

    def inspect(self, fields: dict[str, str]) -> dict[str, object]:
        n = len(self.clean)
        if (
            set(fields) != set(FIELDS)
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
        plan = Router(menu, self.shadows, 6, prefix, t)
        row = self.stale[i] if source == "old" else menu[j]
        event = secrets.token_hex(16)
        context = context_for(plan, event, self.binding, b)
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
            return (row[k] + int(k == prefix[0] and fields["change"] == "1")) % 6

        out = audit(plan, predict, b, context, key.public_key(), answer)
        out.update(
            event=event,
            policy_binding=self.binding,
            service=fields["service"],
            source=source,
            budget=b,
            tolerance=t,
            changed=fields["change"] == "1",
        )
        # Aggregate counterfactuals are separate from the observed signed answer.
        d = conflicts_for(plan, self.stale * 2, b)[:n]
        out["comparison"] = dict(
            arms=n,
            none=sum(not js for _, js in d),
            length=sum(all(p >= n for p in js) for _, js in d),
            journal=sum(k not in js for k, js in d),
        )
        return out
