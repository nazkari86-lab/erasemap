"""Change only pooler.weight storage in the real singleton minibatch, then undo it."""

import argparse
import copy
import json
import platform
from pathlib import Path

import torch
from torch.nn import functional as F

from experiments.bank77 import Network, check, from_parquet, signature
from experiments.kernel77 import shifted
from experiments.run_bert_base import digest, hash_state, model_hash
from scripts.audit_random77 import design
from scripts.large_inputs import load_model, verify


def run(seed, mode, smoke=False):
    torch.set_num_threads(4)
    torch.use_deterministic_algorithms(True)
    info, _, order = design(seed, mode)
    n = next(i for i, row in enumerate(order) if i >= info["cut"] and len(row) == 1)
    check(order[n] == [7310], "Unexpected singleton")
    check(verify({"bert", "bank"}) == info["pins"], "Inputs")
    _, train, test = from_parquet()
    check(signature(train + test) == info["corpus"], "Corpus")
    base, tok = load_model("bert", historical_layout=True)
    torch.manual_seed(seed)
    m = Network(base)
    check(signature(model_hash(m)) == info["init"], "Initial weights")
    ids = tok([s for s, _ in train + test], return_attention_mask=False, truncation=False)[
        "input_ids"
    ]
    check(signature(ids) == info["tokens"], "Tokenizer")
    x = torch.nn.utils.rnn.pad_sequence([torch.tensor(r) for r in ids], batch_first=True)
    target = torch.tensor([k for _, k in train + test])
    adam = torch.optim.AdamW(m.parameters(), lr=4e-5, foreach=False)
    m.train()

    def forward(model, i):
        torch.manual_seed(100000 * seed + i)
        rows = order[i]
        z = x[rows, : max(len(ids[k]) for k in rows)]
        logits = model(z, z.ne(0).long())
        return logits, F.cross_entropy(logits, target[rows])

    for i in range(0 if smoke else n):
        adam.param_groups[0]["lr"] = 4e-5 * min((i + 1) / 62, (628 - i) / 566)
        adam.zero_grad(set_to_none=True)
        _, loss = forward(m, i)
        loss.backward()
        adam.step()
        if i % 40 == 0:
            print("trained", i + 1, float(loss.detach()), flush=True)
    adam.zero_grad(set_to_none=True)
    state = hash_state((m, adam))
    clone = copy.deepcopy(m)
    check(model_hash(m) == model_hash(clone), "Checkpoint identity")
    hidden = []
    rows = {}

    def observe(net, tag):
        values = {}

        def hook(_layer, inputs, out):
            hidden.append(inputs[0].detach().clone())
            values.update(input=digest(inputs[0]), dense=digest(out))

        dense = net.base.pooler.dense
        handle = dense.register_forward_hook(hook)
        try:
            logits, loss = forward(net, n)
            values.update(
                offset=dense.weight.data_ptr() % 64,
                bias=dense.bias.data_ptr() % 64,
                logits=digest(logits),
                loss=float(loss.detach()),
            )
            loss.backward()
            values.update(gradient=digest(net.base.embeddings.word_embeddings.weight.grad))
            net.zero_grad(set_to_none=True)
        finally:
            handle.remove()
        rows[tag] = values

    observe(m, "raw")
    observe(clone, "copy")
    for net, tag, offset in [(m, "weight_only", 0), (clone, "undo_copy", 56)]:
        layer = net.base.pooler.dense
        keep = layer.weight
        layer.weight = torch.nn.Parameter(shifted(keep.detach(), offset))
        check(torch.equal(keep, layer.weight), "Weight mutation")
        observe(net, tag)
        layer.weight = keep
    observe(m, "restored")
    check(hash_state((m, adam)) == state, "Undeclared update")
    check(all(torch.equal(v, hidden[0]) for v in hidden), "Encoder itself changed")
    probe = {}
    with torch.no_grad():
        for threads in (4, 1):
            torch.set_num_threads(threads)
            d = m.base.pooler.dense
            a = F.linear(hidden[0], d.weight, d.bias)
            b = F.linear(hidden[0], clone.base.pooler.dense.weight, d.bias)
            probe[str(threads)] = dict(
                raw=digest(a),
                aligned=digest(b),
                changed=int((a != b).sum()),
                maximum=float((a - b).abs().max()),
            )
    cpu = platform.processor()
    if Path("/proc/cpuinfo").exists():
        cpu = next(
            t.split(":", 1)[1].strip()
            for t in Path("/proc/cpuinfo").read_text().splitlines()
            if t.startswith("model name")
        )
    return dict(
        smoke=smoke,
        cpu=cpu,
        torch=torch.__version__,
        mode=mode,
        seed=seed,
        step=n + 1,
        kept=order[n],
        schedule=info["schedule"],
        state=state,
        measurements=rows,
        probe=probe,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("seed", type=int)
    p.add_argument("mode", choices=["topics", "early"])
    p.add_argument("out", type=Path)
    p.add_argument("--smoke", action="store_true")
    args = p.parse_args()
    result = run(args.seed, args.mode, args.smoke)
    args.out.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    print(result["cpu"], result["step"], result["probe"])
