"""Extract additional disjoint test rows. No access to test accuracy during selection."""

import argparse
import json
import random
from pathlib import Path

import torch
import transformers
from safetensors.torch import save_file
from tokenizers import Tokenizer
from torch.nn import functional as F

from experiments import vision16
from experiments.bank77 import get_original
from experiments.scale16 import MODELS, ROOT, SIZES, capture, download, sha
from scripts.fetch_bank77 import fetch

D = ROOT / "benchmark/scale16"


def selection(key, labels):
    old = json.loads((D / f"{key}-Darwin.json").read_bytes())["meta"]["inputs"]
    exclude = {i for split, i, _ in old if split}
    if key != "vlm":
        exclude.update(json.loads((D.parent / "bank77/source.json").read_bytes())["overlap_norm"])
    rng = random.Random(161617)
    ids = []
    for label in range(10 if key == "vlm" else 77):
        ids.extend(
            rng.sample(
                [i for i, y in enumerate(labels) if label == y and i not in exclude],
                8 if key == "vlm" else 4,
            )
        )
    rng.shuffle(ids)
    return ids


def batches(key, folder, shard):
    tok = Tokenizer.from_file(str(folder / "tokenizer.json"))
    if key == "vlm":
        pins = json.loads(vision16.PINS.read_bytes())
        labels = vision16.load(pins, "t10k", 10000, False)
        raw = vision16.load(pins, "t10k", 10000, True)
        pixels = torch.frombuffer(bytearray(raw), dtype=torch.uint8).view(10000, 1, 28, 28)
        ids = selection(key, labels)[20 * shard : 20 * (shard + 1)]
        seq = (
            [0, 49152]
            + [49153] * 81
            + [49152]
            + tok.encode("What is this item?", add_special_tokens=False).ids
        )
        for start in range(0, len(ids), 4):
            rows = ids[start : start + 4]
            x = F.interpolate(
                pixels[rows].float(), (384, 384), mode="bilinear", align_corners=False
            )
            images = (x / 127.5 - 1).repeat(1, 3, 1, 1).unsqueeze(1)
            yield (
                rows,
                dict(input_ids=torch.tensor([seq] * len(rows)), pixel_values=images),
                [-1] * len(rows),
            )
    else:
        _, _, test = fetch(get_original, Path.home() / ".cache/erasemap/polyai")
        ids = selection(key, [y for _, y in test])
        for start in range(0, len(ids), 16):
            rows = ids[start : start + 16]
            seq = [[*tok.encode(test[i][0], add_special_tokens=False).ids[:31], 0] for i in rows]
            width = max(map(len, seq))
            yield (
                rows,
                dict(input_ids=torch.tensor([t + [0] * (width - len(t)) for t in seq])),
                [len(t) - 1 for t in seq],
            )


def extract(task, out):
    key = task.rstrip("0123")
    shard = int(task[-1]) if key == "vlm" else 0
    folder = ROOT / "private" / key
    torch.set_num_threads(4)
    torch.use_deterministic_algorithms(True)
    download(key, folder)
    cfg = transformers.AutoConfig.from_pretrained(folder, local_files_only=True)
    model, info = getattr(transformers, cfg.architectures[0]).from_pretrained(
        folder,
        local_files_only=True,
        attn_implementation="eager",
        dtype=torch.float32,
        use_safetensors=True,
        output_loading_info=True,
    )
    model.eval().requires_grad_(False)
    if sum(p.numel() for p in model.parameters()) != SIZES[key] or any(
        info.get(k) for k in ("missing_keys", "mismatched_keys", "error_msgs")
    ):
        raise ValueError("Incomplete model")
    collected = []
    indexes = []
    for rows, inputs, idx in batches(key, folder, shard):
        collected.append(capture(model, key, inputs, idx))
        indexes.extend(rows)
        print(task, len(indexes), flush=True)
    x = {k: torch.cat([v[k] for v in collected]) for k in ("h", "z")}
    out.mkdir(exist_ok=True, parents=True)
    save_file(x, out / "test.safetensors")
    (out / "meta.json").write_text(
        json.dumps(
            dict(
                task=task,
                ids=indexes,
                features=sha(out / "test.safetensors"),
                model=MODELS[key],
                code=sha(Path(__file__)),
            ),
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("task", choices=["smol", "pythia", "vlm0", "vlm1", "vlm2", "vlm3"])
    p.add_argument("output", type=Path)
    args = p.parse_args()
    extract(args.task, args.output)
