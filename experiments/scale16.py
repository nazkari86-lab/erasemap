"""Sealed inputs for the final-projection deletion experiment, CPU only."""

import argparse
import hashlib
import json
import os
import platform
import random
import subprocess
from pathlib import Path

import torch
import transformers
from safetensors.torch import save_file
from tokenizers import Tokenizer
from torch.nn import functional as F

from experiments import vision16
from experiments.bank77 import get_original
from scripts.fetch_bank77 import fetch

ROOT = Path(__file__).resolve().parents[1]
PINS = ROOT / "benchmark/scale16/pins.json"
MODELS = json.loads(PINS.read_bytes())
SIZES = {"smol": 1711376384, "pythia": 2775208960, "vlm": 2246272880}


def sha(file):
    with file.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def download(key, folder):
    spec = MODELS[key]
    folder.mkdir(exist_ok=True, parents=True)
    for filename, expected in spec["sha256"].items():
        dest = folder / filename
        if not dest.exists():
            url = "https://huggingface.co/{}/resolve/{}/{}".format(
                spec["id"], spec["revision"], filename
            )
            print("Fetching", url)
            tmp = dest.with_suffix(".partial")
            subprocess.run(
                ["curl", "-fsSL", "--retry", "4", "--max-time", "1200", "-o", str(tmp), url],
                check=True,
            )
            if sha(tmp) != expected:
                raise ValueError(f"bad checksum {filename} ({tmp.stat().st_size} bytes)")
            tmp.replace(dest)
        elif sha(dest) != expected:
            raise ValueError(f"bad local file {dest}")
    if (folder / "model.safetensors").stat().st_size != spec["size"]:
        raise ValueError("size")


def batches(key, folder):
    tok = Tokenizer.from_file(str(folder / "tokenizer.json"))
    visual = key == "vlm"
    k = 10 if visual else 77
    if visual:
        vision16.CACHE.mkdir(exist_ok=True)
        pins = json.loads(vision16.PINS.read_bytes())
        rows = []
        for split, n in [("train", 60000), ("t10k", 10000)]:
            labels = vision16.load(pins, split, n, False)
            raw = vision16.load(pins, split, n, True)
            pixels = torch.frombuffer(bytearray(raw), dtype=torch.uint8).view(n, 1, 28, 28)
            rows.append((pixels, labels))
    else:
        names, train, test = fetch(get_original, Path.home() / ".cache/erasemap/polyai")
        if (len(names), len(train), len(test)) != (77, 10003, 3080):
            raise ValueError("bad split")
        rows = [list(zip(*r, strict=True)) for r in (train, test)]
    manifest = []
    samples = []
    counts = (12, 8) if visual else (6, 2)
    for split, ((values, labels), n) in enumerate(zip(rows, counts, strict=True)):
        rng = random.Random(1600 + split)
        ids = [
            i
            for label in range(k)
            for i in rng.sample([i for i, y in enumerate(labels) if y == label], n)
        ]
        rng.shuffle(ids)
        for i in ids:
            samples.append(values[i])
            manifest.append([split, i, labels[i]])
    if visual:
        # A single global tile. Same question and token IDs for every photograph.
        pixels = torch.stack(samples)
        pixels = torch.cat([pixels, torch.full_like(pixels[:1], 128)])
        ids = (
            [0, 49152]
            + [49153] * 81
            + [49152]
            + tok.encode("What is this item?", add_special_tokens=False).ids
        )
        for i in range(0, len(pixels), 4):
            x = F.interpolate(
                pixels[i : i + 4].float(), (384, 384), mode="bilinear", align_corners=False
            )
            img = (x / 127.5 - 1).repeat(1, 3, 1, 1).unsqueeze(1)
            yield (
                manifest,
                dict(input_ids=torch.tensor([ids] * len(img)), pixel_values=img),
                [-1] * len(img),
            )
    else:
        for i in range(0, len(samples), 16):
            # Right padding cannot affect earlier positions under causal attention.
            tokens = [
                [*tok.encode(s, add_special_tokens=False).ids[:31], 0] for s in samples[i : i + 16]
            ]
            width = max(map(len, tokens))
            yield (
                manifest,
                dict(input_ids=torch.tensor([t + [0] * (width - len(t)) for t in tokens])),
                [len(t) - 1 for t in tokens],
            )


def parts(model, key):
    if key == "pythia":
        text = model.gpt_neox
        return text, text.layers[-1].mlp.dense_4h_to_h, text.final_layer_norm
    text = model.model.text_model if key == "vlm" else model.model
    return model.model, text.layers[-1].mlp.down_proj, text.norm


@torch.no_grad()
def capture(model, key, inputs, idx):
    body, proj, norm = parts(model, key)
    out = {}

    def hook(name):
        def remember(module, args):
            out[name] = args[0][torch.arange(len(idx)), idx].clone()

        return remember

    hooks = [m.register_forward_pre_hook(hook(n)) for m, n in [(proj, "z"), (norm, "h")]]
    try:
        hidden = body(**inputs, use_cache=False).last_hidden_state
    finally:
        for h in hooks:
            h.remove()
    target = hidden[torch.arange(len(idx)), idx]
    torch.testing.assert_close(norm(out["h"]), target, atol=2e-5, rtol=1e-5)
    return out


def run(key, folder, out):
    torch.set_num_threads(min(os.cpu_count() or 1, 4))
    torch.set_num_interop_threads(1)
    torch.use_deterministic_algorithms(True)
    os.environ["HF_DEACTIVATE_ASYNC_LOAD"] = "1"
    download(key, folder)
    cfg = transformers.AutoConfig.from_pretrained(folder, local_files_only=True)
    cls = getattr(transformers, cfg.architectures[0])
    model, info = cls.from_pretrained(
        folder,
        local_files_only=True,
        attn_implementation="eager",
        dtype=torch.float32,
        use_safetensors=True,
        output_loading_info=True,
    )
    extras = [
        s
        for s in info["unexpected_keys"]
        if not (
            key == "pythia"
            and s.endswith((".attention.bias", ".attention.masked_bias", ".rotary_emb.inv_freq"))
        )
    ]
    if extras or any(info.get(k) for k in ("missing_keys", "mismatched_keys", "error_msgs")):
        raise ValueError(str(info)[:1500])
    model.eval().requires_grad_(False)
    n = sum(x.numel() for x in model.parameters())
    if n != SIZES[key]:
        raise ValueError(n)
    _body, proj, norm = parts(model, key)
    print("Loaded", key, n, proj, norm)
    extracted = []
    for i, (manifest, inputs, idx) in enumerate(batches(key, folder)):
        extracted.append(capture(model, key, inputs, idx))
        if i % 4 == 0:
            print("Forward", i, len(manifest))
    features = {name: torch.cat([x[name] for x in extracted]) for name in ["h", "z"]}
    features.update({"norm_" + k: v.clone() for k, v in norm.state_dict().items()})
    if any(not x.isfinite().all() for x in features.values()):
        raise ValueError("non-finite features")
    out.mkdir(exist_ok=True, parents=True)
    save_file(features, out / "features.safetensors")
    eps = norm.eps if key == "pythia" else norm.variance_epsilon
    meta = dict(
        model=key,
        params=n,
        inputs=manifest,
        weights=MODELS[key],
        eps=eps,
        projection=next(n for n, m in model.named_modules() if m is proj),
        shapes={k: list(v.shape) for k, v in features.items()},
        torch=torch.__version__,
        transformers=transformers.__version__,
        python=platform.python_version(),
        code=sha(Path(__file__)),
        features=sha(out / "features.safetensors"),
        run=os.getenv("GITHUB_RUN_ID"),
        commit=os.getenv("GITHUB_SHA"),
    )
    (out / "inputs.json").write_text(json.dumps(meta, indent=1) + "\n")
    print("Features", meta["shapes"], meta["features"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", choices=MODELS)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(args.model, ROOT / "private" / args.model, args.output)
