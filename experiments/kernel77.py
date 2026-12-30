"""Element-level layout probes for BERT's pooler on the actual four trial schedules."""

import argparse
import json
import platform
from pathlib import Path

import torch
from torch.nn import functional as F

from experiments.bank77 import check
from experiments.run_bert_base import digest
from scripts.audit_random77 import design
from scripts.large_inputs import load_model, verify


def shifted(tensor, offset):
    data = torch.empty(tensor.numel() + 16, dtype=torch.float32)
    view = data[offset // 4 : offset // 4 + tensor.numel()].view_as(tensor)
    view.copy_(tensor)
    check(view.data_ptr() % 64 == offset and torch.equal(view, tensor), "Layout")
    return view


@torch.no_grad()
def run():
    torch.use_deterministic_algorithms(True)
    verify({"bert"})
    model, _ = load_model("bert", historical_layout=True)
    layer = model.pooler.dense
    w, b = layer.weight.detach(), layer.bias.detach()
    raw, aligned, shifted_again = [(shifted(w, i), shifted(b, i)) for i in (56, 0, 56)]
    cpu = platform.processor()
    if Path("/proc/cpuinfo").is_file():
        cpu = next(
            x.split(":", 1)[1].strip()
            for x in Path("/proc/cpuinfo").read_text().splitlines()
            if x.startswith("model name")
        )
    out = dict(cpu=cpu, torch=torch.__version__, cases=[], schedule={})
    sizes = set()
    for seed, mode in [
        (13, "topics"),
        (37, "topics"),
        (71, "topics"),
        (71, "early"),
        (13, "early"),
        (37, "early"),
        (37, "single"),
    ]:
        c, _, rows = design(seed, mode)
        pairs = [
            [i + 1, len(row)] for i, row in enumerate(rows) if i >= c["cut"] and len(row) != 32
        ]
        out["schedule"][f"{mode}{seed}"] = pairs
        sizes.update(len(row) for row in rows)
    for threads in (4, 1):
        torch.set_num_threads(threads)
        torch.manual_seed(13)
        for batch in sorted(sizes):
            x = torch.randn(batch, 768)

            def evaluate(fn, x=x):
                values = [
                    fn(x, *pair)
                    for pair in (
                        raw,
                        aligned,
                        shifted_again,
                        (raw[0], aligned[1]),
                        (aligned[0], raw[1]),
                        (w, b),
                    )
                ]
                gap = (values[0] - values[1]).abs()
                return dict(
                    neq=int(torch.count_nonzero(gap)),
                    max=float(gap.max()),
                    hashes=[digest(v) for v in values],
                )

            out["cases"].append(
                dict(
                    batch=batch,
                    threads=threads,
                    linear=evaluate(F.linear),
                    backward=evaluate(lambda v, weight, _: v @ weight),
                    matmul=evaluate(lambda v, weight, _: v @ weight.t()),
                    layernorm=evaluate(lambda v, _, bias: F.layer_norm(v, (768,), bias, bias)),
                )
            )
    return out


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("out", type=Path)
    result = run()
    for row in result["cases"]:
        print(
            result["cpu"],
            row["threads"],
            row["batch"],
            {k: v["neq"] for k, v in row.items() if isinstance(v, dict)},
        )
    p.parse_args().out.write_text(json.dumps(result, allow_nan=False) + "\n")
