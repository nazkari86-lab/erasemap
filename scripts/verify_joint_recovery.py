"""Run a real snapshot and a model deployment through the joint dashboard endpoint."""

from __future__ import annotations

import json
from math import log2
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from erasemap.live_derived_demo import model_comparison
from erasemap.live_model_demo import _artifact, _deployment
from erasemap.live_recovery_demo import PopulationDemo
from erasemap.live_stores import load_stores
from scripts.verify_qdrant_recovery import _seed_points, call, dashboard, qdrant_container

COLLECTION = "erasemap_population"
COUNTRY = "KAZ"


def verify(root: Path, image: str, platform: str) -> dict[str, Any]:
    with TemporaryDirectory(prefix="erasemap-joint-") as directory:
        population = root / "population"
        demo = PopulationDemo(population, load_stores(population / "stores.json"), Path(directory))
        before, retained = demo.population_comparison(COUNTRY)
        model = model_comparison(COUNTRY, before, retained)
        old, raw = _artifact(model["before"]["fit"])
        current, _ = _artifact(model["after"]["fit"])
        file = Path(directory) / f"{old}.json"
        file.write_bytes(raw)
        points: list[dict[str, Any]] = [
            dict(
                id=i,
                vector=[(year - 2000) / 20, log2(size / 1_000_000)],
                payload=dict(subject_id=owner, year=year),
            )
            for i, (owner, year, size) in enumerate(before, 1)
        ]
        removed = [p["id"] for p in points if p["payload"]["subject_id"] == COUNTRY]
        kept = [p["id"] for p in points if p["id"] not in removed]
        with (
            qdrant_container(image, platform=platform) as qdrant,
            _deployment(current, model["after"]["fit"], file) as endpoint,
            dashboard() as (panel, headers),
        ):
            snapshot = _seed_points(qdrant, COLLECTION, points)
            call(
                qdrant, f"/collections/{COLLECTION}/points/delete?wait=true",
                method="POST", payload={"points": removed},
            )

            def send(action: str, **fields: str) -> dict[str, Any]:
                response: dict[str, Any] = call(
                    panel, "/api/audit-" + action, method="POST", headers=headers, payload=fields
                )
                return response

            send(
                "connect-qdrant", url=qdrant, collection=COLLECTION, key="", field="subject_id",
                subject_type="keyword", restored="",
            )
            send(
                "connect-model", live_url=endpoint + "/predict", live_key="", copy_url="",
                copy_key="", restore_url=endpoint + "/restore", restore_key="",
            )
            tests = [
                dict(name="2024", role="subject", input="2024", rule="at_most", value="2.45"),
                dict(name="2020", role="control", input="2020", rule="at_least", value="0"),
            ]
            saved = send(
                "probe-set", subject=COUNTRY, input_type="scalar", tests=json.dumps(tests)
            )
            result = call(
                panel,
                "/api/audit-restore-both",
                method="POST",
                payload=snapshot,
                headers={
                    **headers,
                    "Content-Type": "application/octet-stream",
                    "X-EraSeMap-Subject": COUNTRY,
                    "X-EraSeMap-Revision": saved["revision"],
                    "X-EraSeMap-Checkpoint": old,
                },
            )
            if result["errors"] or result["subject"] != COUNTRY:
                raise RuntimeError("Combined restore did not complete")
            q, m = result["reports"]["qdrant"], result["reports"]["model"]

            def ids(name: str) -> list[int]:
                page = call(
                    qdrant, f"/collections/{name}/points/scroll", method="POST",
                    payload={"limit": 256, "with_payload": False, "with_vector": False},
                )["result"]
                if page["next_page_offset"] is not None:
                    raise RuntimeError("Unexpected point inventory")
                return [row["id"] for row in page["points"]]

            actual = [m[key]["probes"][0]["prediction"] for key in ("live", "restored")]
            if (
                not all(
                    r["live_stable"] and r["assessment"]["status"] == "RETURN_DETECTED"
                    and r["subject"] == COUNTRY for r in (q, m)
                )
                or q["live"]["count"] != 0
                or q["returned_count"] != len(removed)
                or q["restored"]["count"] != len(removed)
                or len(removed) != 25
                or len(kept) != len(retained)
                or ids(COLLECTION) != kept
                or ids(q["recovery"]["collection"]) != [p["id"] for p in points]
                or m["restored"]["version"] != old
                or m["live"]["version"] != current
                or actual != [model[k]["predictions"][-1] for k in ("after", "before")]
            ):
                raise RuntimeError("Combined observations differ from direct checks")
            return {
                "subject": COUNTRY, "source": "World Bank SP.POP.TOTL, 2000-2024",
                "scope": "local integration, fixed example threshold from known predictions",
                "control_points_retained": len(kept),
                "points_returned": q["returned_count"],
                "growth_percent": actual,
                "training_years": model["training_years"],
                "reports": result["reports"],
            }
