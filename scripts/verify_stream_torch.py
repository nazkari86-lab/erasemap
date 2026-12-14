"""Recompute every clean stream-v1 round from scratch with CPU PyTorch."""

import argparse
import csv
import gzip
import hashlib
import json
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path

import torch
import verify_har_mlp_torch as mlp

Row = tuple[list[int], int]


def tensors(rows: list[Row]) -> mlp.Batch:
    x, y = zip(*rows, strict=True)
    return torch.tensor(x, dtype=torch.float64) / 10000, torch.tensor(y, dtype=torch.long)


def interleave(rows: list[Row]) -> list[Row]:
    gestures = [[] for _ in range(6)]
    for row in rows:
        gestures[row[1]].append(row)
    if any(len(group) != 10 for group in gestures):
        raise ValueError("Expected ten EMG windows per gesture and session")
    return [row for window in zip(*gestures, strict=True) for row in window]


def load_data(dataset: dict) -> tuple[mlp.Training, mlp.Batch]:
    key = dataset["key"]
    raw = gzip.decompress((mlp.ROOT / dataset["path"]).read_bytes())
    if hashlib.sha256(raw).hexdigest() != dataset["sha256"]:
        raise ValueError(f"{key} decompressed SHA-256 mismatch")

    sessions: dict[tuple[int, int], list[Row]] = defaultdict(list)
    test = []
    for fields in csv.reader(raw.decode("ascii").splitlines()):
        if key == "emg":
            owner, session, _, label, *features = map(int, fields)
        elif key == "har":
            owner, label, *features = map(int, fields[1:])
            if fields[0] == "train" and owner == 30:
                continue
            session = 1  # Split the complete sequence for this owner below.
        else:
            raise ValueError(f"Unsupported dataset {key}")
        row = (features, label - 1)
        if owner in dataset["test"]:
            test.append(row)
        elif owner in dataset["train"]:
            sessions[owner, session].append(row)
        else:
            raise ValueError(f"Unexpected {key} owner {owner}")

    # Integer slice IDs for fit(): i and N+i belong to original train position i.
    n = len(dataset["train"])
    train = {}
    for i, owner in enumerate(dataset["train"]):
        if key == "emg":
            first = interleave(sessions[owner, 1])
            second = interleave(sessions[owner, 2])
        else:
            rows = sessions[owner, 1]
            mid = len(rows) // 2
            first, second = rows[:mid], rows[mid:]
        for slice_id, part in ((i, first), (n + i, second)):
            x, y = tensors(part)
            train[slice_id] = tuple(zip(x.split(32), y.split(32), strict=True))
    return train, tensors(test)


def cases(protocol: dict, dataset: dict) -> Iterable[dict]:
    train, (x, labels) = load_data(dataset)
    owners = dataset["train"]
    n = len(owners)
    for seed in protocol["seeds"]:
        for start in protocol["starts"]:
            arrivals = list(range(n))
            deleted = []
            for r in range(protocol["rounds"]):
                deleted.append(owners[(start + 7 * r) % n])
                arrivals.extend(n + i for i in range(r, n, 5))

                # Filter the entire history, including both earlier and delayed arrivals.
                shards = [[] for _ in range(mlp.SHARDS)]
                training_rows = steps = 0
                for slice_id in arrivals:
                    i = slice_id % n
                    if owners[i] in deleted:
                        continue
                    shards[i % mlp.SHARDS].append(slice_id)
                    training_rows += sum(len(y) for _, y in train[slice_id])
                    steps += 2 * len(train[slice_id])

                states = [
                    mlp.fit(mlp.initialize(seed, shard), slices, train)
                    for shard, slices in enumerate(shards)
                ]
                predictions = mlp.predict(states, x)
                yield {
                    "dataset": dataset["key"],
                    "seed": seed,
                    "start": start,
                    "round": r + 1,
                    "deleted": deleted.copy(),
                    "training_rows": training_rows,
                    "steps": steps,
                    "labels_sha256": hashlib.sha256(bytes(predictions.tolist())).hexdigest(),
                    **mlp.record(states, predictions, labels),
                }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    torch.set_num_threads(1)
    torch.set_num_interop_threads(1)
    protocol = json.loads((mlp.ROOT / "benchmark/stream-v1.json").read_text(encoding="utf-8"))
    if protocol["schema"] != "erasemap.stream.v1":
        raise ValueError("Unsupported stream specification")
    result = {
        "schema": protocol["schema"],
        "torch_version": str(torch.__version__),
        "cases": [case for data in protocol["datasets"] for case in cases(protocol, data)],
    }
    payload = json.dumps(result, allow_nan=False, separators=(",", ":"))
    args.output.write_text(payload + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
