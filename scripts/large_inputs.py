"""Fetch explicitly requested data only. Pin both the bytes and the upstream revision."""

import argparse
import json
import shutil
import ssl
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

from scripts.text_inputs import CACHE as BANK
from scripts.text_inputs import MANIFEST as SMALL
from scripts.text_inputs import validate

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "benchmark/large_inputs.json"
CACHE = BANK.parent / "large10"


def verify(parts, download=False, root=CACHE, bank=BANK):
    pins = {}
    for source, folder in [(SMALL, bank), (MANIFEST, root)]:
        for name, meta in json.loads(source.read_text()).items():
            if name.split("/")[0] not in parts:
                continue
            path = folder / name
            if download and not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                ctx = ssl.create_default_context()
                try:
                    import certifi

                    ctx.load_verify_locations(certifi.where())
                except ImportError:
                    pass
                with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
                    transfer = Path(tmp.name)
                try:
                    with (
                        urlopen(meta["url"], timeout=240, context=ctx) as src,
                        transfer.open("wb") as dst,
                    ):
                        shutil.copyfileobj(src, dst, length=1024 * 1024)
                    validate(transfer, meta)
                    transfer.replace(path)
                finally:
                    transfer.unlink(missing_ok=True)
            if not path.is_file():
                raise ValueError(f"Missing input {name}. Use scripts.large_inputs --download")
            validate(path, meta)
            pins[name] = meta["sha256"]
    return pins


def materialize(tensor):
    """Use the CPU allocator for both fresh fits and restored parameters before AdamW exists."""
    import torch

    owned = tensor.detach().clone(memory_format=torch.contiguous_format)
    if owned.device.type != "cpu" or owned.storage_offset() or owned.data_ptr() % 64:
        raise ValueError("Expected owned CPU storage with 64-byte alignment")
    return owned


def load_model(kind, *, historical_layout=False):
    import torch
    from safetensors.torch import load_file
    from transformers import BertConfig, BertModel, BertTokenizer

    path = CACHE / kind
    cfg = BertConfig.from_json_file(path / "config.json")
    with torch.device("meta"):
        model = BertModel(cfg)
    # Nonpersistent index buffers cannot remain on meta.
    model.embeddings.position_ids = torch.arange(cfg.max_position_embeddings).expand((1, -1))
    model.embeddings.token_type_ids = torch.zeros(
        (1, cfg.max_position_embeddings), dtype=torch.long
    )
    weights = {
        k.removeprefix("bert.").replace(".gamma", ".weight").replace(".beta", ".bias"): v
        for k, v in load_file(path / "model.safetensors").items()
        if not k.startswith("cls.") and k != "embeddings.position_ids"
    }
    # Historical layout is only for reconstructing v0.14.0 discrepancies.
    if not historical_layout:
        weights = {k: materialize(v) for k, v in weights.items()}
    model.load_state_dict(weights, strict=True, assign=True)
    tokenizer = BertTokenizer(vocab=str(path / "vocab.txt"), do_lower_case=True)
    if tokenizer.vocab_size != cfg.vocab_size or any(
        p.dtype != torch.float32 for p in model.parameters()
    ):
        raise ValueError("Unexpected architecture")
    return model, tokenizer


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--download", action="store_true")
    ap.add_argument(
        "--parts",
        nargs="+",
        choices=("bank", "bert", "bge", "tofu"),
        default=["bank", "bert", "bge", "tofu"],
    )
    a = ap.parse_args()
    print(json.dumps(verify(a.parts, a.download), sort_keys=True))
