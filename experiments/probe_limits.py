import torch

from erasemap.adam_probe import Probe


def step(first, second, g):
    w = torch.nn.Parameter(torch.tensor([1.0]))
    opt = torch.optim.AdamW([w], lr=0.1, betas=(0.5, 0.5), weight_decay=0, foreach=False)
    opt.state[w] = {
        "step": torch.tensor(2.0),
        "exp_avg": torch.tensor([float(first)]),
        "exp_avg_sq": torch.tensor([float(second)]),
    }
    w.grad = torch.tensor([float(g)])
    opt.step()
    return w.item()


def outputs(m, vs):
    return [[step(m, v, g) for g in (1, -1)] for v in vs]


def check():
    cancel = outputs(-1, [2, 4])
    collision = outputs(0, [1, 1 + 2**-23])
    clock = [
        Probe(t, 1, amplitude=1, beta1=0.5, beta2=0.5, eps=1, decay=0).simulate(0, 0, v)
        for t, v in ((3, 53 / 28), (4, 169 / 120))
    ]
    if cancel[0][0] != cancel[1][0] or cancel[0][1] == cancel[1][1]:
        raise ValueError("Expected single-probe ambiguity")
    if collision[0] != collision[1] or clock[0] != clock[1]:
        raise ValueError("Probe collision was not reproduced")
    return dict(cancel=cancel, fp32=collision, unknown_step=clock)


if __name__ == "__main__":
    print(check())
