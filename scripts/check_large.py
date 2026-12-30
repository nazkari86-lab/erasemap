"""Offline check of saved observations, never a substitute for rerunning training."""

import hashlib
import json
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[1]


def require(test, detail):
    if not test:
        raise ValueError(detail)


def sha(path):
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


# Original protocol in commit 5ae40d87. The distributed text has an editorial
# change on line 5. Check both hashes separately and keep the six reports intact.
RECORDED_PROTOCOL = "eb8f489434a36020506f79f379a3352bbb33698b2baa7df96d988ec84eb15f54"
DISTRIBUTED_PROTOCOL = "300b0bb9f398e911e20f29e7b91f0a6f3d393b9395b5a0ea328ed9d94619a86b"


def check_protocol(record):
    require(sha("benchmark/large10.txt") == DISTRIBUTED_PROTOCOL, "Protocol changed")
    require(record["protocol"] == RECORDED_PROTOCOL, "Unexpected historical protocol")


def read(name):
    return json.loads((ROOT / "benchmark/results" / (name + ".json")).read_text())


def check_bert(platform, seed):
    record = read(f"bert-base-{platform}{seed}")
    require(record["code"] == sha("experiments/run_bert_base.py"), "BERT source changed")
    check_protocol(record)
    study = record["study"]
    require(study["seed"] == seed and study["trainable"] == 109485316, "Wrong BERT")
    require(study["trainable"] >= study["changed_scalars"] > 100000000, "Weight count")
    require(study["changed_tensors"] == study["optimizer_tensors"] == 201, "Not all layers")
    trials = study["trials"]
    require(len(trials) == 5, "Incomplete deletion set")
    for i, t in enumerate(trials):
        target = [36 * y + (8 * i if i < 4 else 8 * y + 1) for y in range(4)]
        require(t["request"] == i and t["removed_indices"] == target, "Changed deletion")
        require(t["repair"]["steps"] == [16, 12, 8, 4, 16][i] and t["full"]["steps"] == 16, "Steps")
        for when in ("now", "next"):
            require(t["exact"] and t["repair"][when] == t["full"][when], "State mismatch")
            for key in ("weights", "logits", "optimizer"):
                require(len(bytes.fromhex(t["full"][when][key])) == 32, "Invalid digest")
        require(t["stale_now"]["max_gap"] == 0 < t["stale_next"]["max_gap"], "Stale control")
        require(t["stale_state"]["optimizer"] != t["full"]["now"]["optimizer"], "Bad control")
        require(t["stale_state"]["weights"] == t["full"]["now"]["weights"], "Weights changed")
    return trials


def check_bge(suffix):
    r = read("large-ridge" + suffix)
    q = read("tofu-recovery" + suffix)
    require(r["code"] == sha("experiments/run_large_ridge.py"), "Ridge source changed")
    require(q["code"] == sha("experiments/tofu_recovery.py"), "Qdrant source changed")
    require(r["info"]["code"] == sha("experiments/large_features.py"), "BGE source changed")
    check_protocol(r)
    b = r["bank"]["trials"]
    require(
        [(t["seed"], t["removed"]) for t in b]
        == [(s, n) for s in (13, 37, 71) for n in (1, 10, 100, 1000)],
        "Missing BANKING77 trial",
    )
    tofu = r["tofu"]["trials"]
    require([t["removed"] for t in tofu] == [40, 200, 400], "Missing split")
    require(all(t["exact_stats"] and t["exact_weights"] for t in b + tofu), "Refit failed")
    require(all(t["exact_future"] for t in b), "Continuation failed")
    for t, x in zip(tofu, q["trials"], strict=True):
        require(t["split"] == x["split"] and t["solution"] == x["clean_weights"], "Model mismatch")
        n = t["removed"]
        require(x["inventory"] == [n, 0, n, 0] and x["remaining"] == 4000 - n, "Bad snapshot")
        m = t["removed_hits"]
        require(
            x["top1_exact_id"] == [m["before"], m["after"], 0, m["after"], 0], "Unexpected hits"
        )
    return round(median(t["median_ms"]["full"] / t["median_ms"]["partial"] for t in b), 2), q[
        "trials"
    ]


def main():
    linux = [r for seed in (13, 37, 71) for r in check_bert("linux", seed)]
    mac = check_bert("mac", 13)
    print("Сверка сохранённых отчётов. Обучение и Docker не запускались.")
    print(f"BERT-Base · Linux {len(linux)}/15 · Mac {len(mac)}/5")
    print(
        "Шаги на Linux",
        sum(t["repair"]["steps"] for t in linux),
        "из",
        sum(t["full"]["steps"] for t in linux),
    )
    for suffix in ("", "-linux"):
        ratio, rows = check_bge(suffix)
        print("Linux" if suffix else "Mac", "· BGE, 12 классификаторов · медиана ускорения", ratio)
        for row in rows:
            print(
                row["target_ids"],
                "пар · модель, индекс, архив, повтор",
                " → ".join(str(x) for x in row["top1_exact_id"]),
            )


if __name__ == "__main__":
    main()
