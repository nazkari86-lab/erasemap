"""CSV-only reference for two fully trained transformers. No EraSeMap imports.

This program accepts no checkpoints, deletion list, training schedule or saved
predictions. It runs one prospectively chosen early example on both networks.
"""

import argparse
import csv
import hashlib
import json
import random
from pathlib import Path

import torch
from safetensors import safe_open
from tokenizers import Tokenizer
from transformers import BertConfig, BertModel, BertTokenizer, RobertaConfig, RobertaModel

SEED = 71
CACHE = Path.home() / ".cache/erasemap"
ROUND = 6773120
DRAW = "90c7c082c7b5fbac18f5788b0ef7eabb4b63bfa3d47e2a0d25654f586e606a40"
CORPUS = json.loads(
    (Path(__file__).resolve().parents[1] / "benchmark/bank77/source.json").read_bytes()
)["corpus"]
WEIGHTS = {
    "bert": "68d45e234eb4a928074dfd868cead0219ab85354cc53d20e772753c6bb9169d3",
    "roberta": "5bde1d28afb363d0103324efeb5afc8b2b397fe5e04beabb9b1ef355255ade81",
}


def check(ok):
    if not ok:
        raise ValueError("Invalid reference input or calculation")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def compact(value):
    return sha(json.dumps(value, separators=(",", ":"), sort_keys=True).encode())


def tensor(value):
    check(torch.isfinite(value).all().item())
    return sha(value.detach().numpy().tobytes(order="C"))


def csv_inputs():
    items = []
    for part in ["train", "test"]:
        with (CACHE / "polyai" / (part + ".csv")).open(encoding="utf-8", newline="") as source:
            items.extend((r["text"], r["category"]) for r in csv.DictReader(source))
    names = sorted({category for _, category in items})
    y = [names.index(k) for _, k in items]
    text = [s for s, _ in items]
    check(
        len(items) == 13083
        and len(names) == 77
        and compact(list(zip(text, y, strict=True))) == CORPUS
    )
    return text, y


def make_steps(labels, length):
    groups = [[], []]
    for topic in range(77):
        indices = [k for k, y in enumerate(labels[:10003]) if y == topic]
        indices.sort(key=lambda k: sha(b"71/" + str(k).encode()))
        split = len(indices) // 5
        groups[0].extend(indices[split:])
        groups[1].extend(indices[:split])
    omit = min(groups[0], key=lambda k: sha(f"random77/{DRAW}/71/early/{k}".encode()))
    order = []
    for segment, group in enumerate(groups):
        for pass_no in (0, 1):
            rng = random.Random(710 + 10 * segment + pass_no)
            positions = list(range(len(group)))
            rng.shuffle(positions)
            ranked = sorted(map(group.__getitem__, positions), key=length.__getitem__)
            starts = list(range(0, len(ranked), 32))
            rng.shuffle(starts)
            for offset in starts:
                order.append(ranked[offset : offset + 32])
    first = next(i for i, batch in enumerate(order) if omit in batch)
    cut = (first // 32) * 32
    check(cut == 160 and len(order) == 628)
    for batch in order:
        if omit in batch:
            batch.remove(omit)
    check(sorted(i for row in order for i in row) == sorted(list(set(range(10003)) - {omit}) * 2))
    more = sorted(
        (k for k in groups[0] if k != omit),
        key=lambda k: sha(b"continuation/71/" + str(k).encode()),
    )[:32]
    return omit, cut, order, more


def network(model):
    path = CACHE / "large10" / model
    weights = path / "model.safetensors"
    with weights.open("rb") as src:
        check(hashlib.file_digest(src, "sha256").hexdigest() == WEIGHTS[model])
    cfg = (BertConfig if model == "bert" else RobertaConfig).from_json_file(path / "config.json")
    cls = BertModel if model == "bert" else RobertaModel
    net = torch.nn.Module()
    net.base = cls(cfg, add_pooling_layer=model == "bert")
    with safe_open(weights, framework="pt", device="cpu") as f:
        state = {}
        for name in f.keys():
            if name.startswith(model + ".") and not name.endswith(".position_ids"):
                k = name.split(".", 1)[1].replace(".gamma", ".weight").replace(".beta", ".bias")
                state[k] = f.get_tensor(name)
        net.base.load_state_dict(state, strict=True, assign=False)
    torch.manual_seed(SEED)
    net.head = torch.nn.Linear(768, 77)
    check(all(p.requires_grad and p.data_ptr() % 64 == 0 for p in net.parameters()))
    return net


def signature(net, adam):
    group = adam.state_dict()
    params = {key: tensor(t) for key, t in net.state_dict().items()}
    moments = {
        str(k): {key: tensor(t) for key, t in item.items()} for k, item in group["state"].items()
    }
    return dict(
        weights=sha(json.dumps(params, sort_keys=True).encode()),
        optimizer=sha(json.dumps([moments, group["param_groups"]], sort_keys=True).encode()),
    )


def run(model):
    torch.set_num_threads(4)
    torch.use_deterministic_algorithms(True)
    texts, labels = csv_inputs()
    tok = BertTokenizer(vocab=str(CACHE / "large10/bert/vocab.txt"), do_lower_case=True)
    ids = tok(texts, return_attention_mask=False, truncation=False)["input_ids"]
    gone, cut, steps, extra = make_steps(labels, list(map(len, ids)))
    if model == "roberta":
        tokenizer = Tokenizer.from_file(str(CACHE / "large10/roberta/tokenizer.json"))
        ids = [v.ids for v in tokenizer.encode_batch(texts)]
    pad = 0 if model == "bert" else 1
    net = network(model)
    learner = torch.optim.AdamW(net.parameters(), lr=0.00004, foreach=False)
    lens = list(map(len, ids))
    report = dict(
        model=model,
        seed=SEED,
        mode="early",
        round=ROUND,
        excluded=[gone],
        cut=cut,
        schedule=compact(steps),
        continuation=extra,
        tokens=compact(ids),
        corpus=CORPUS,
        init=compact({k: tensor(v) for k, v in net.state_dict().items()}),
        count=sum(t.numel() for t in net.parameters()),
        threads=4,
        oracle=sha(Path(__file__).read_bytes()),
    )

    def forward(indices):
        check(gone not in indices)
        width = max(lens[i] for i in indices)
        batch = torch.tensor(
            [ids[i] + [pad] * (width - lens[i]) for i in indices], dtype=torch.long
        )
        encoded = net.base(batch, attention_mask=(batch != pad).long())
        return net.head(
            encoded.pooler_output if model == "bert" else encoded.last_hidden_state[:, 0]
        )

    def step(batch, t):
        net.train()
        torch.manual_seed(7100000 + t)
        learner.zero_grad(set_to_none=True)
        lr = min((t + 1) / 62, (628 - t) / 566) * 0.00004 if t < 628 else 0.00002
        learner.param_groups[0]["lr"] = lr
        out = forward(batch)
        loss = torch.nn.CrossEntropyLoss()(out, torch.tensor([labels[k] for k in batch]))
        check(torch.isfinite(loss).item())
        loss.backward()
        learner.step()
        if t % 60 == 0:
            print(t + 1, round(loss.item(), 5), flush=True)

    @torch.no_grad()
    def evaluate():
        net.eval()
        test = sorted(range(10003, 13083), key=lens.__getitem__)
        scores = torch.cat([forward(test[k : k + 64]) for k in range(0, 3080, 64)])
        actual = scores[torch.argsort(torch.tensor(test))]
        pred = actual.argmax(1).tolist()
        correct = sum(i == j for i, j in zip(pred, labels[10003:], strict=True))
        return dict(signature(net, learner), logits=tensor(actual), pred=pred, correct=correct)

    for t, batch in enumerate(steps):
        if t == cut:
            report["checkpoint"] = signature(net, learner)
        step(batch, t)
    report["now"] = evaluate()
    step(extra, 628)
    report["next"] = evaluate()
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("model", choices=["bert", "roberta"])
    p.add_argument("out", type=Path)
    a = p.parse_args()
    answer = run(a.model)
    with a.out.open("x") as output:
        json.dump(answer, output, separators=(",", ":"), allow_nan=False)
