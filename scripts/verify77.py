"""Offline consistency of published BERT, centroid and ridge reports and per-topic scores."""

import argparse
import json
from statistics import mean

from erasemap.cpu_profile import differences
from erasemap.replay_audit import compare
from scripts.audit_bank77 import REPORTS, ROOT, SEEDS, main, metrics, pair, require, sha, unique


def load(name):
    return json.loads((REPORTS / name).read_bytes(), object_pairs_hook=unique)


def fixed_report(device, labels, *, reference=None):
    data = load(f"fixed-{device}.json") if reference is None else reference
    for field, path in [
        ("code", "experiments/fixed77.py"),
        ("solver", "experiments/run_large_ridge.py"),
        ("protocol", "benchmark/bank77/fixed.txt"),
    ]:
        require(data[field] == sha((ROOT / path).read_bytes()), "Changed fixed experiment")
    info = data["info"]
    require(info["code"] == sha((ROOT / "experiments/large_features.py").read_bytes()), "Extractor")
    require(
        info["bank"]["rows"] == 13083 and info["frozen"] == 109482240 and info["scale"] == 4096,
        "Features",
    )
    pins = {}
    for manifest in ["large_inputs", "text_inputs"]:
        records = json.loads((ROOT / "benchmark" / (manifest + ".json")).read_bytes())
        pins.update(
            {k: v["sha256"] for k, v in records.items() if k.startswith(("bank/", "bge/", "tofu/"))}
        )
    require(pins == info["pins"], "Wrong files")
    if device == "linux" and reference is None:
        require(
            sha((REPORTS / "fixed-linux.json").read_bytes()) == load("fixed-job.json")["file"],
            "Linux report",
        )
    require([t["seed"] for t in data["trials"]] == list(SEEDS), "Missing trial")
    result = []
    for t in data["trials"]:
        c = load(f"repair-{t['seed']}.json")["common"]
        require(
            t["removed"] == c["excluded"] and t["continuation"] == c["continuation"],
            "Training rows",
        )
        for stage, ref in [("now", "original_refit"), ("after", "future_refit")]:
            for key in ("A", "C", "weights", "scores"):
                require(
                    t[stage][key] == t[ref][key] and len(bytes.fromhex(t[stage][key])) == 32,
                    "Refit",
                )
                other = data["before"] if stage == "now" else t["stale"]
                require(t[stage][key] != other[key], "Control does not change")
        entry = {"seed": t["seed"]}
        for method in ("centroid", "ridge"):
            preds = [o[method] for o in (data["before"], t["now"], t["after"], t["stale"])]
            before, now, after, stale = [metrics(labels, v) for v in preds]

            def differences(x, y):
                return sum(i != j for i, j in zip(x, y, strict=True))

            entry[method] = dict(
                before=before["correct"],
                after=after["correct"],
                stale=stale["correct"],
                different=differences(*preds[:2]),
                stale_changes=differences(*preds[2:]),
                **{k: v for k, v in now.items() if k != "errors"},
            )
        result.append(entry)
    return result


def checked():
    original = main(REPORTS)
    require(original == load("summary.json"), "Original summary")
    src = load("source.json")
    result = dict(
        bert=[], mac=fixed_report("mac", src["labels"]), linux=fixed_report("linux", src["labels"])
    )
    profiles = load("cpu.json")
    for seed in SEEDS:
        for name in ("repair", "matched", "refit"):
            expected_job = (
                load(f"matched/job-{seed}.json")
                if name == "matched"
                else load("jobs.json")[f"replay ({seed}, {name})"]
            )
            cpu = profiles[f"{name}-{seed}"]
            require(
                cpu["id"] == expected_job["job"] and cpu["model"] == expected_job["cpu"],
                "CPU job mismatch",
            )
            differences(cpu, profiles[f"repair-{seed}"])
        repair = load(f"repair-{seed}.json")
        control = load(f"matched/refit-{seed}.json")
        job = load(f"matched/job-{seed}.json")
        require(job["cpu"] == load("jobs.json")[f"replay ({seed}, repair)"]["cpu"], "Different CPU")
        require(
            job["file"] == sha((REPORTS / f"matched/refit-{seed}.json").read_bytes()),
            "Matched archive",
        )
        follow = pair(repair, control, src, seed)
        base = compare(repair, load(f"refit-{seed}.json"))
        matched = compare(repair, control)
        require(
            (matched["status"] == "MATCH")
            == all(follow[k] for k in ("checkpoint", "now", "after")),
            "State",
        )
        result["bert"].append(dict(original=base, matched=matched, seconds=follow["total_s"]))
    return result


def followup():
    """An additional hardware-controlled refit, kept outside the original comparison."""
    profile = load("cpu.json")["repair-71"]
    differences(profile, profile)
    job = load("flags/job-71.json")
    require(job["cpu"] == profile["model"] and job["flags"] == profile["sha256"], "CPU flags")
    require(job["file"] == sha((REPORTS / "flags/refit-71.json").read_bytes()), "Refit digest")
    repaired, refit = load("repair-71.json"), load("flags/refit-71.json")
    stats = pair(repaired, refit, load("source.json"), 71)
    observed = compare(repaired, refit)
    require(observed == job["result"], "Incorrect follow-up")
    require(
        (observed["status"] == "MATCH") == all(stats[k] for k in ("checkpoint", "now", "after")),
        "Follow-up state",
    )
    return observed


def report(result):
    print("BERT-Base  ·  77 тем  ·  10 003 обучающих текстов  ·  3 080 тестовых")
    states = {
        "BASELINE_DRIFT": "исходные состояния различаются",
        "MATCH": "полное совпадение",
        "RESUME_MISMATCH": "различие после продолжения",
        "REPAIR_MISMATCH": "различие после удаления",
    }
    for group, label in [
        ("original", "Исходные пары"),
        ("matched", "Одинаковые модели процессоров"),
    ]:
        print(label)
        for row in result["bert"]:
            r = row[group]
            n = r["changed_predictions"]
            print(f"  {r['seed']}  {states[r['status']]}, различия — {n['now']} и {n['next']}")
    extra = followup()
    n = extra["changed_predictions"]
    print("Дополнительный запуск 71 · одинаковые профили CPU")
    print(f"  {states[extra['status']]}, различия — {n['now']} и {n['next']}")
    for platform in ["mac", "linux"]:
        print("BGE", platform, "· фиксированный кодировщик · совпали статистики и линейные веса")
        for method in ("centroid", "ridge"):
            avg = mean(v[method]["accuracy"] for v in result[platform])
            print(f"  {method}  {100 * avg:.2f}%")
    print("Проверены сохранённые отчёты. Повторного обучения не было.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    options = parser.parse_args()
    results = checked()
    if options.write:
        with (REPORTS / "control.json").open("x") as out:
            json.dump(results, out, separators=(",", ":"))
            out.write("\n")
    require(results == load("control.json"), "Changed comparison")
    report(results)
