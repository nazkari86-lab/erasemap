"""Reference trainer. No repair optimizer, saved model, prefix or replay routine is imported."""

import copy
import hashlib
import json
import random

import torch
from torch import nn
from torch.nn import functional as F


class Reference(nn.Module):
    def __init__(self, x, k):
        super().__init__()
        d = x["h"].size(1)
        self.left = nn.Linear(x["z"].size(1), 16, bias=False)
        self.right = nn.Linear(16, d, bias=False)
        self.right.weight.data.zero_()
        self.output = nn.Linear(d, k)

    def forward(self, x, which):
        offset = F.linear(F.linear(x["z"][which], self.left.weight), self.right.weight)
        a = x["h"][which] + offset
        w = x["norm_weight"]
        if x.get("norm_bias") is None:
            a = a * torch.rsqrt(torch.mean(a.square(), dim=1, keepdim=True) + 0.00001) * w
        else:
            a = F.layer_norm(a, w.size(), w, x["norm_bias"])
        return self.output(F.normalize(a, p=2, dim=1) * 16)


def checkpoint(net, opt):
    def digest(t):
        return hashlib.sha256(t.detach().numpy().tobytes()).hexdigest()

    slots = [{k: digest(t) for k, t in opt.state.get(p, {}).items()} for p in net.parameters()]
    payload = json.dumps(
        [opt.state_dict()["param_groups"], slots], sort_keys=True, separators=(",", ":")
    )
    return dict(
        weights=[digest(p) for p in net.parameters()],
        adam=hashlib.sha256(payload.encode()).hexdigest(),
    )


def clean(x, y, seed, gone, cut, extra):
    n = 120 if len(y) == 200 else 462
    eligible = set(range(n)).difference(gone)
    if len(eligible) != n - len(gone) or not set(extra) <= eligible:
        raise ValueError("invalid exclusions")
    torch.manual_seed(seed)
    net = Reference(x, len(set(y.tolist())))
    opt = torch.optim.AdamW(net.parameters(), lr=0.002, foreach=False)

    def step(ids):
        if ids:
            opt.zero_grad(set_to_none=True)
            nn.CrossEntropyLoss()(net(x, ids), y[ids]).backward()
            opt.step()
            opt.zero_grad(set_to_none=True)

    count = 0
    for j in range(6):
        order = list(range(n))
        random.Random(seed + j).shuffle(order)
        for start in range(0, n, 16):
            if count == cut:
                prefix = checkpoint(net, opt)
            step(list(filter(eligible.__contains__, order[start : start + 16])))
            count += 1
    before = copy.deepcopy((net, opt))
    step(extra)
    return before, prefix, (net, opt)
