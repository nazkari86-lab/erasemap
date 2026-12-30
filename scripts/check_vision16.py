"""Recompute Fashion-MNIST schedules and metrics offline, without importing the trainer."""

import argparse
import csv
import hashlib
import json
import random
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PINS = "a62cf60ec92007d548612889f2a326df20d14e5e4f458edd470773410f19583e"
TENSORS = (8 * 5 * 5, 8, 16 * 8 * 3 * 3, 16, 10 * 16 * 7 * 7, 10)
SEEDS = (13, 37, 71)


def need(ok, message):
    if not ok:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def signature(value):
    return sha(json.dumps(value, sort_keys=True, separators=(",", ":")).encode())


def read(path):
    def unique(pairs):
        obj = dict(pairs)
        need(len(obj) == len(pairs), "Duplicate field")
        return obj

    def invalid(value):
        raise ValueError(f"Unexpected number {value}")

    return json.loads(
        path.read_bytes(), object_pairs_hook=unique, parse_constant=invalid, parse_float=invalid
    )


def fields(obj, **expected):
    for key, value in expected.items():
        need(signature(obj[key]) == signature(value), f"Wrong {key}")


def design(seed):
    rows = []
    for n in range(2):
        ids = list(range(60000))
        random.Random(seed + n).shuffle(ids)
        rows.extend(ids[i : i + 128] for i in range(0, 60000, 128))
    pool = [i for batch in rows[352:469] for i in batch]
    gone = random.Random(1000 + seed).sample(pool, 128)
    return rows, gone


def request(order, gone):
    drop = set(gone)
    clean = [[i for i in row if i not in drop] for row in order]
    first = next(n for n, row in enumerate(order) if drop.intersection(row))
    need(first >= 352 and all(clean) and len(drop) == len(gone), "Unsafe deletion")
    for start in (0, 469):
        kept = [i for row in clean[start : start + 469] for i in row]
        need(len(kept) == 60000 - len(gone) and set(kept) == set(range(60000)) - drop, "Coverage")
    return dict(
        excluded=gone,
        first=first,
        schedule=signature(clean),
        refit_steps=938,
        replay_steps=586,
        refit_images=2 * (60000 - len(gone)),
        replay_images=2 * (60000 - len(gone)) - 45056,
    )


def digests(item, keys):
    need(set(item) == set(keys), "Unexpected state fields")
    for value in item.values():
        need(isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value), "Malformed hash")


def coverage(values):
    need(isinstance(values, list) and len(values) == len(TENSORS), "Tensor count")
    for v, size in zip(values, TENSORS, strict=True):
        need(type(v) is int and 0 < v <= size, "Invalid tensor coverage")


def classes(value):
    need(isinstance(value, str) and re.fullmatch("[0-9]{70000}", value), "Class vector")


def check_answers(labels, answers):
    signatures = {}
    for key, item in answers.items():
        need(set(item) == {"pred", "true_ppm"}, "Answer fields")
        classes(item["pred"])
        probs = item["true_ppm"]
        need(isinstance(probs, list) and len(probs) == 70000, "Probability count")
        for truth, guess, p in zip(labels, item["pred"], probs, strict=True):
            need(type(p) is int and 0 <= p <= 1000000, "Probability range")
            need(p >= 100000 if truth == guess else p <= 500000, "Impossible probability")
        signatures[key] = signature(item)
    return signatures


def controls(arms):
    for arm in arms.values():
        need(set(arm) == {"now", "next"}, "Missing stage")
        for key in ("weights", "optimizer", "logits"):
            need(arm["now"][key] != arm["next"][key], "Inactive update")
    ref, stale, baseline = arms["refit"], arms["stale"], arms["baseline"]
    need(ref == arms["repair"], "Replay and refit disagree")
    expected = dict(ref["now"], optimizer=baseline["now"]["optimizer"])
    need(stale["now"] == expected, "Invalid stale control")
    for key in ("weights", "optimizer", "logits"):
        need(ref["now"][key] != baseline["now"][key], "Missing deletion effect")
        need(stale["next"][key] != ref["next"][key], "Stale control did not diverge")


def measure(item, ref, labels, indices):
    correct = confidence = different = gap = 0
    pred, prob = item["pred"], item["true_ppm"]
    clean, target = ref["pred"], ref["true_ppm"]
    for i in indices:
        correct += pred[i] == labels[i]
        confidence += prob[i]
        different += pred[i] != clean[i]
        gap += abs(prob[i] - target[i])
    return dict(
        correct=correct,
        true_ppm_sum=confidence,
        different_from_refit=different,
        abs_ppm_from_refit=gap,
    )


def recalculate(arms, answers, labels, excluded):
    drop = set(excluded)
    sets = dict(
        removed=excluded,
        retained=[i for i in range(60000) if i not in drop],
        test=range(60000, 70000),
    )
    result = {}
    for phase in ("now", "next"):
        data = {k: answers[arm[phase]["logits"]] for k, arm in arms.items()}
        result[phase] = {
            group: dict(
                n=len(indices),
                **{k: measure(v, data["refit"], labels, indices) for k, v in data.items()},
            )
            for group, indices in sets.items()
        }
    return result


def validate(report):
    pins = ROOT / "benchmark/vision16/pins.json"
    need(sha(pins.read_bytes()) == PINS, "Unexpected input manifest")
    fields(
        report,
        format="vision16",
        pins=PINS,
        device="cpu",
        threads=1,
        parameters=sum(TENSORS),
        code=sha((ROOT / "experiments/vision16.py").read_bytes()),
    )
    for name in ("machine", "system", "torch", "numpy", "python"):
        need(isinstance(report[name], str) and report[name], "Missing environment")
    labels = report["labels"]
    classes(labels)
    for split, chars in (("train", labels[:60000]), ("t10k", labels[60000:])):
        expected = read(pins)["files"][split + "-labels-idx1-ubyte.gz"]["payload_sha256"]
        need(sha(bytes(map(int, chars))) == expected, "Incorrect official labels")
    answers = report["answers"]
    signatures = check_answers(labels, answers)
    observed = {}
    need(len(report["runs"]) == 3, "Missing seeds")
    rows = []
    for run, seed in zip(report["runs"], SEEDS, strict=True):
        order, batch = design(seed)
        fields(run, seed=seed, schedule=signature(order), cut=352, extra=order[0])
        digests(run["checkpoint"], ("weights", "optimizer"))
        coverage(run["changed"])
        need(set(run["cases"]) == {"single", "batch"}, "Missing request")
        for mode, gone in (("single", batch[:1]), ("batch", batch)):
            case = run["cases"][mode]
            fields(case, **request(order, gone), refit_checkpoint=run["checkpoint"])
            coverage(case["changed"]["refit"])
            fields(case["changed"], repair=case["changed"]["refit"])
            need(set(case["arms"]) == {"refit", "repair", "stale"}, "Missing arm")
            arms = dict(case["arms"], baseline=run["baseline"])
            for arm in arms.values():
                for state in arm.values():
                    digests(state, ("weights", "optimizer", "logits", "answers"))
                    logits = state["logits"]
                    need(signatures.get(logits) == state["answers"], "Answer checksum")
                    need(observed.setdefault(state["weights"], logits) == logits, "Logit conflict")
            controls(arms)
            metrics = recalculate(arms, answers, labels, gone)
            fields(case, summary=metrics)
            for phase, groups in metrics.items():
                for group, data in groups.items():
                    rows.append(
                        [
                            seed,
                            mode,
                            phase,
                            group,
                            data["n"],
                            *(data[k]["correct"] for k in ("baseline", "refit", "repair", "stale")),
                            *(
                                data[k]["different_from_refit"]
                                for k in ("baseline", "repair", "stale")
                            ),
                            data["baseline"]["abs_ppm_from_refit"] / (1000000 * data["n"]),
                        ]
                    )
    need(set(observed.values()) == set(answers), "Unused answers")
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("result", type=Path)
    try:
        rows = validate(read(parser.parse_args().result))
    except (KeyError, TypeError, ValueError, OSError) as exc:
        parser.error(str(exc))
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(
        "seed,mode,phase,group,n,baseline_ok,refit_ok,repair_ok,stale_ok,"
        "baseline_vs_refit,repair_vs_refit,stale_vs_refit,mean_abs_baseline_ptrue_gap".split(",")
    )
    writer.writerows(rows)
