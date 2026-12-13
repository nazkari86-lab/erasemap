"""Reproduce the open-data recovery experiment using the installed EraSeMap package."""

from __future__ import annotations

import argparse
import json
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from erasemap import __version__
from erasemap.live_derived_demo import model_comparison, vector_comparison
from erasemap.live_model_demo import model_checkpoint_demo
from erasemap.live_recovery_demo import ARCHIVES, PopulationDemo
from erasemap.live_stores import inspect, load_stores, prepare

_COUNTRIES = ("KAZ", "KGZ", "TJK", "TKM", "UZB")


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def reproduce(root: Path, *, checkpoint: bool = False) -> dict[str, Any]:
    stores = load_stores(root / "stores.json")
    tracked = [root / filename for filename in ARCHIVES.values()]
    tracked.extend(Path(store.location) for store in stores)
    digests = {path: sha256(path.read_bytes()).hexdigest() for path in tracked}
    records = []
    with TemporaryDirectory(prefix="erasemap-population-check-") as folder:
        demo = PopulationDemo(root, stores, Path(folder))
        for subject in _COUNTRIES:
            demo.reset()
            before = prepare(demo.active, subject)
            deleted = demo.delete(subject, before["plan_digest"])
            replay = demo.recover(subject)
            missing = demo.recover(subject, missing=True)
            ordinary = [store["ordinary"] for store in replay["stores"]]
            protected = [store["protected"] for store in replay["stores"]]
            retained = [store["retained"] for store in replay["stores"]]
            _require(
                ordinary == [25, 5]
                and protected == [0, 0]
                and retained == [100, 20]
                and replay["status"] == "PASS"
                and deleted["after"]["status"] == "ABSENT_IN_REGISTERED_STORES",
                f"{subject}: SQLite replay disagrees with the reference.",
            )
            _require(
                missing["status"] == "UNVERIFIED"
                and missing["verified"] == 1
                and missing["registered"] == 2,
                f"{subject}: incomplete recovery did not defer confirmation.",
            )
            source, reduced = demo.population_comparison(subject)
            vector = vector_comparison(subject, source, reduced)
            model = model_comparison(subject, source, reduced)
            targets = [vector[stage]["target_points"] for stage in ("before", "stale", "after")]
            _require(
                targets == [25, 25, 0] and vector["after"]["points"] == 100,
                f"{subject}: unexpected vector counts.",
            )
            _require(
                model["before"]["target_training_rows"] == 19
                and model["after"]["target_training_rows"] == 0
                and model["stale"]["predictions"] == model["before"]["predictions"]
                and model["mean_absolute_delta"] > 0,
                f"{subject}: training set or inference comparison differs.",
            )
            case = {
                "country": subject,
                "ordinary": ordinary,
                "replayed": protected,
                "retained": retained,
                "incomplete": missing["status"],
                "vector_counts": targets,
                "model_mean_absolute_delta_pp": model["mean_absolute_delta"],
            }
            if checkpoint:
                restored = model_checkpoint_demo(demo, subject)
                _require(
                    restored["returned"] is True and restored["live_stable"] is True,
                    f"{subject}: persisted model did not restore its original forecast.",
                )
                live, copy = restored["live"], restored["restored"]
                assert isinstance(live, dict) and isinstance(copy, dict)
                live_score = live["probes"][0]["prediction"]
                restored_score = copy["probes"][0]["prediction"]
                _require(
                    live_score == model["after"]["predictions"][-1]
                    and restored_score == model["before"]["predictions"][-1]
                    and copy["controls_passed"] == copy["controls_total"] == 2,
                    f"{subject}: served forecasts differ from the reference results.",
                )
                case["checkpoint"] = {
                    "year": restored["test_year"],
                    "live_growth_percent": live_score,
                    "restored_growth_percent": restored_score,
                    "live_stable": restored["live_stable"],
                    "sha256": restored["checkpoint_sha256"],
                }
            records.append(case)
        demo.reset()
        _require(inspect(demo.active, "KAZ")["status"] == "PRESENT", "Reset did not restore data.")
    _require(
        digests == {path: sha256(path.read_bytes()).hexdigest() for path in tracked},
        "An input SQLite file changed during the experiment.",
    )
    return {
        "erasemap_version": __version__,
        "status": "PASS",
        "scope": "local public population dataset, each country removed in a separate replay",
        "archive_sha256": {path.name: digests[path] for path in tracked[: len(ARCHIVES)]},
        "cases": records,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "dataset", type=Path, help="Directory with stores.json and the two archives"
    )
    parser.add_argument("--output", type=Path, help="Optional path for the JSON report")
    parser.add_argument(
        "--checkpoint", action="store_true", help="Also verify model restore over loopback HTTP"
    )
    args = parser.parse_args()
    report = reproduce(args.dataset.resolve(), checkpoint=args.checkpoint)
    result = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(result, encoding="utf-8")
    print(result, end="")


if __name__ == "__main__":
    main()
