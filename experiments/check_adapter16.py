"""Numerical calibration of cached versus in-model adaptation on reduced random networks."""

import json

import torch
import transformers
from torch.nn import functional as F

from experiments.scale16 import MODELS, ROOT, batches, capture, parts, sha
from experiments.scale_replay import Adapter


def calibrate(key, folder):
    for file in ("config.json", "tokenizer.json"):
        if sha(folder / file) != MODELS[key]["sha256"][file]:
            raise ValueError(file)
    torch.manual_seed(2026)
    cfg = transformers.AutoConfig.from_pretrained(folder, local_files_only=True)
    cls = getattr(transformers, cfg.architectures[0])
    text = cfg.text_config if key == "vlm" else cfg
    text.hidden_size = 64
    text.num_attention_heads = text.num_key_value_heads = 4
    text.intermediate_size = 96
    text.num_hidden_layers = 2
    text.head_dim = 16
    if key == "vlm":
        v = cfg.vision_config
        v.hidden_size = 64
        v.num_hidden_layers = 1
        v.intermediate_size = 96
        v.num_attention_heads = 4
    cfg._attn_implementation = "eager"
    model = cls(cfg).float().eval().requires_grad_(False)
    body, proj, norm = parts(model, key)
    _, inputs, idx = next(batches(key, folder))
    x = capture(model, key, inputs, idx)
    x.update({"norm_" + k: v for k, v in norm.state_dict().items()})
    adapter = Adapter(96, 64, 10 if key == "vlm" else 77)
    with torch.no_grad():
        adapter.b.weight.normal_(std=0.02)

    def add(module, args, res):
        return res + adapter.b(adapter.a(args[0]))

    hook = proj.register_forward_hook(add)
    try:
        hidden = body(**inputs, use_cache=False).last_hidden_state
    finally:
        hook.remove()
    real = adapter.head(16 * F.normalize(hidden[torch.arange(len(idx)), idx], dim=-1))
    cached = adapter(x, slice(None))

    def grad(scores):
        return torch.autograd.grad(
            F.cross_entropy(scores, torch.arange(len(idx)) % scores.shape[-1]),
            tuple(adapter.parameters()),
        )

    first, second = grad(real), grad(cached)
    torch.testing.assert_close(real, cached, atol=2e-5, rtol=1e-5)
    torch.testing.assert_close(first, second, atol=2e-5, rtol=1e-5)
    return dict(
        reduced_random_model=key,
        batch=len(idx),
        max_score_error=(real - cached).detach().abs().max().item(),
        max_grad_error=max(float((a - b).abs().max()) for a, b in zip(first, second, strict=True)),
    )


if __name__ == "__main__":
    torch.set_num_threads(1)
    print(json.dumps([calibrate(k, ROOT / "private" / k) for k in MODELS], indent=2))
