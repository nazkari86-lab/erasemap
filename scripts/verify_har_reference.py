"""Independently refit UCI HAR deletion prefixes and their next updates with Ridge."""

import argparse
import hashlib
import json
from decimal import ROUND_HALF_EVEN, Decimal
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import numpy as np
from sklearn.linear_model import Ridge

SHA256 = "c00b803081a5c797cd5e4b83700a9810b38d53d9d84e01917e090e1fdbc81031"
TEST_IDS = {2, 4, 9, 10, 12, 13, 18, 20, 24}
TRAIN_IDS = set(range(1, 31)) - TEST_IDS
UPDATE_ID = 30
COLUMNS = (*range(1, 7), *range(41, 47), *range(121, 127))  # Publisher's 1-based indices.


def quantize(token: bytes) -> float:
    scaled = Decimal(token.decode("ascii")) * 10_000
    return int(scaled.to_integral_value(rounding=ROUND_HALF_EVEN)) / 10_000


def read_split(
    archive: ZipFile, split: str, size: int, expected_ids: set[int]
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    folder = f"UCI HAR Dataset/{split}"
    with archive.open(f"{folder}/subject_{split}.txt") as stream:
        subjects = np.loadtxt(stream, dtype=np.int64)
    with archive.open(f"{folder}/y_{split}.txt") as stream:
        labels = np.loadtxt(stream, dtype=np.int64)
    if subjects.shape != (size,) or set(subjects) != expected_ids:
        raise ValueError(f"Unexpected {split} subject split")
    if labels.shape != (size,) or set(labels) != set(range(1, 7)):
        raise ValueError(f"Unexpected {split} labels")

    rows = []
    with archive.open(f"{folder}/X_{split}.txt") as stream:
        for line in stream:
            tokens = line.split()
            if len(tokens) != 561:
                raise ValueError(f"Unexpected {split} feature count")
            rows.append([quantize(tokens[i - 1]) for i in COLUMNS])
    if len(rows) != size:
        raise ValueError(f"Unexpected {split} row count")
    return np.asarray(rows, dtype=np.float64), labels, subjects


def reference(path: Path) -> list[dict]:
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise ValueError("UCI HAR archive SHA-256 mismatch")
    with (
        ZipFile(BytesIO(data)) as outer,
        ZipFile(BytesIO(outer.read("UCI HAR Dataset.zip"))) as inner,
    ):
        x, labels, subjects = read_split(inner, "train", 7352, TRAIN_IDS)
        test_x, test_labels, _ = read_split(inner, "test", 2947, TEST_IDS)

    update = subjects == UPDATE_ID
    if np.count_nonzero(update) != 383:
        raise ValueError("Unexpected update row count")
    targets = np.eye(6, dtype=np.float64)[labels - 1]

    def refit(keep: np.ndarray) -> dict:
        model = Ridge(solver="svd", alpha=1.0, fit_intercept=True)
        model.fit(x[keep], targets[keep])
        predicted = model.predict(test_x).argmax(axis=1) + 1
        return {
            "n": int(keep.sum()),
            "correct": int(np.count_nonzero(predicted == test_labels)),
            "weights": np.vstack((model.intercept_, model.coef_.T)).tolist(),
        }

    participants = sorted(TRAIN_IDS - {UPDATE_ID})
    cases = []
    for start in range(len(participants)):
        order = participants[start:] + participants[:start]
        for length in range(1, 6):
            deleted = order[:length]
            retained = ~np.isin(subjects, deleted)
            cases.append(
                {
                    "deleted": deleted,
                    "clean": refit(retained & ~update),
                    "continued": refit(retained),
                }
            )
    return cases


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = {"cases": reference(args.archive)}
    args.output.write_text(json.dumps(result, allow_nan=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
