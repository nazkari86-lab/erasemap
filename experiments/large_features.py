"""Compute quantized normalized CLS features once for the fixed-encoder study."""

import argparse
import hashlib
import json
import platform
import time
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq
import torch
import transformers

from scripts.large_inputs import BANK, CACHE, load_model, verify

SCALE = 4096


def pairs(split):
    return [
        (r["question"], r["answer"])
        for r in map(json.loads, (CACHE / "tofu" / (split + ".json")).read_text().splitlines())
    ]


def bank_rows(tag):
    table = pq.read_table(BANK / "bank" / (tag + "-00000-of-00001.parquet")).to_pydict()
    return list(zip(table["text"], table["label"], strict=True))


def corpora():
    bank = bank_rows("train") + bank_rows("test")
    tofu = sum([pairs(x) for x in ["full", "holdout01", "holdout05", "holdout10"]], [])
    return dict(
        bank=[t for t, _ in bank], question=[t for t, _ in tofu], answer=[a for _, a in tofu]
    )


@torch.no_grad()
def extract(output, device, subset):
    if output.exists():
        raise ValueError("New output required")
    torch.set_num_threads(3)
    info = dict(
        device=device,
        machine=platform.machine(),
        torch=torch.__version__,
        transformers=transformers.__version__,
        scale=SCALE,
        pins=verify({"bge", "bank", "tofu"}),
        code=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    )
    model, tokenizer = load_model("bge")
    model.eval().requires_grad_(False).to(device)
    info["frozen"] = sum(p.numel() for p in model.parameters())
    if info["frozen"] < 100_000_000:
        raise ValueError("Too small")
    arrays = {}
    for name, texts in corpora().items():
        if subset and subset != name:
            continue
        start = time.perf_counter()
        # Single text at inference never depends on other examples. Pad similar lengths together.
        tokens = tokenizer(texts, truncation=True, max_length=96, return_attention_mask=False)[
            "input_ids"
        ]
        order = sorted(range(len(tokens)), key=lambda i: len(tokens[i]))
        destination = np.empty((len(texts), 768), np.int16)
        for first in range(0, len(tokens), 64):
            which = order[first : first + 64]
            batch = tokenizer.pad([{"input_ids": tokens[i]} for i in which], return_tensors="pt")
            x = batch["input_ids"].to(device)
            y = (
                model(input_ids=x, attention_mask=(x != tokenizer.pad_token_id).long())
                .last_hidden_state[:, 0]
                .cpu()
            )
            if not torch.isfinite(y).all() or torch.any(y.norm(dim=1) < 1e-8):
                raise ValueError("Invalid feature")
            destination[which] = (
                (torch.nn.functional.normalize(y, dim=1) * SCALE).round().short().numpy()
            )
            if first % 1024 == 0:
                print(name, first, len(tokens), round(time.perf_counter() - start, 2), flush=True)
        arrays[name] = destination
        info[name] = dict(
            rows=len(tokens),
            seconds=round(time.perf_counter() - start, 3),
            sha256=hashlib.sha256(destination.tobytes()).hexdigest(),
        )
        print(name, info[name], flush=True)
    with output.open("xb") as f:
        np.savez(f, **arrays, info=json.dumps(info))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--device", choices=["cpu", "mps"], default="cpu")
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--subset", choices=["bank", "question", "answer"])
    args = ap.parse_args()
    extract(args.output, args.device, args.subset)
