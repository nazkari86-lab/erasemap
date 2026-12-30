"""Fresh signed trials on the same schedule and two full-size models."""

import argparse
import json
from pathlib import Path

import torch
from safetensors.torch import load_file
from tokenizers import Tokenizer
from transformers import RobertaConfig, RobertaModel

from experiments.bank77 import Network, check, sha
from experiments.random77 import run
from scripts.large_inputs import CACHE, ROOT, materialize, validate

D = ROOT / "benchmark/diagnosis77"
PINS = {
    "config.json": ("ef0185e2aae6e06c5f105a285006952c340e20c7dbf43c86ec82601b13fc45e9", 481),
    "tokenizer.json": ("847bbeab6174d66a88898f729d52fa8d355fafe1bea101cf960dd404581df70e", 1355863),
    "model.safetensors": (
        "5bde1d28afb363d0103324efeb5afc8b2b397fe5e04beabb9b1ef355255ade81",
        498818054,
    ),
}


class RobertaClassifier(Network):
    def forward(self, x, mask):
        return self.head(self.base(input_ids=x, attention_mask=mask).last_hidden_state[:, 0, :])


def roberta():
    directory = CACHE / "roberta"
    for name, (digest, size) in PINS.items():
        validate(directory / name, dict(sha256=digest, size=size))
    cfg = RobertaConfig.from_json_file(directory / "config.json")
    with torch.device("meta"):
        model = RobertaModel(cfg, add_pooling_layer=False)
    model.embeddings.position_ids = torch.arange(cfg.max_position_embeddings).expand((1, -1))
    model.embeddings.token_type_ids = torch.zeros(
        (1, cfg.max_position_embeddings), dtype=torch.long
    )
    tensors = {
        k.removeprefix("roberta."): materialize(v)
        for k, v in load_file(directory / "model.safetensors").items()
        if k.startswith("roberta.") and k != "roberta.embeddings.position_ids"
    }
    model.load_state_dict(tensors, strict=True, assign=True)
    tok = Tokenizer.from_file(str(directory / "tokenizer.json"))

    def tokenize(texts, **_):
        return dict(input_ids=[v.ids for v in tok.encode_batch(texts)])

    return model, tokenize


def main():
    p = argparse.ArgumentParser()
    p.add_argument("model", choices=["bert", "roberta"])
    p.add_argument("mode", choices=["single", "topics", "early"])
    p.add_argument("arm", choices=["repair", "refit"])
    p.add_argument("out", type=Path)
    a = p.parse_args()
    torch.set_num_threads(4)
    torch.use_deterministic_algorithms(True)
    seed = {"single": 13, "topics": 37, "early": 71}[a.mode]
    ans = run(seed, a.mode, a.arm, Path.home() / ".cache/erasemap/polyai", fresh=a.model)
    ans["experiment"] = dict(
        model=a.model,
        threads=4,
        driver=sha(Path(__file__).read_bytes()),
        loader=sha((ROOT / "scripts/large_inputs.py").read_bytes()),
    )
    check(ans["common"]["round"] == 6773120, "Wrong draw")
    with a.out.open("x") as stream:
        json.dump(ans, stream, separators=(",", ":"), allow_nan=False)
    print(a.model, seed, a.mode, a.arm, ans["now"]["correct"])


if __name__ == "__main__":
    main()
