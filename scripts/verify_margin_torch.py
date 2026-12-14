"""Check detection counts with real Adam steps, independently of the margin formula."""

import gzip
import json
from pathlib import Path

import torch

ROOT = Path(__file__).resolve().parents[1] / "benchmark"


def update(w, m, v, t, g):
    p = torch.nn.Parameter(w.clone())
    opt = torch.optim.Adam([p], lr=0.001, foreach=False)
    opt.state[p] = {"exp_avg": m.clone(), "exp_avg_sq": v.clone(), "step": w.new_tensor(float(t))}
    p.grad = g
    opt.step()
    return p.detach()


def main():
    if not str(torch.__version__).startswith("2.12."):
        raise ValueError("Expected PyTorch 2.12")
    torch.set_num_threads(1)
    torch.set_default_dtype(torch.float64)
    raw = gzip.decompress((ROOT / "results/adam-torch-v1.json.gz").read_bytes())
    states = json.loads(raw)["cases"]
    rows = json.loads((ROOT / "results/adam-margin-v1.json").read_bytes())["cases"]
    root = 1.0001 ** (1 / 3)
    totals = {k: [0] * 5 for k in ("fixed", "median", "calibrated")}
    for src, row in zip(states, rows, strict=True):
        w, m, v = (torch.tensor(src[k]) for k in ("weights", "first", "second"))
        t = src["steps"]
        adaptive = root * torch.sqrt((0.999 / 0.001) * v / (1 + root))
        rules = (
            torch.full_like(w, 0.01),
            torch.full_like(w, torch.quantile(adaptive, 0.5)),
            adaptive,
        )
        for name, g in zip(totals, rules, strict=True):

            def den(z, g=g, t=t):
                return torch.sqrt((0.999 * z + 0.001 * g * g) / (1 - 0.999 ** (t + 1))) + 1e-8

            base = [update(w, m, v, t, s * g) for s in (1, -1)]
            for i, score in enumerate(row["levels"]):
                other = v * (1 + score["rho"])
                aligned = m * den(other) / den(v)
                gaps = [
                    (update(w, aligned, other, t, s * g) - ref).abs()
                    for s, ref in zip((1, -1), base, strict=True)
                ]
                count = (torch.maximum(*gaps) > 1e-8).sum().item()
                if count != score[name]:
                    raise ValueError((name, i, count, score[name]))
                totals[name][i] += count
    if len(rows) != 132:
        raise ValueError("Incomplete coverage")
    print(torch.__version__, len(rows), "conditions", totals)


if __name__ == "__main__":
    main()
