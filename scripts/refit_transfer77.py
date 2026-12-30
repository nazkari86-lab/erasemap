"""Reference from CSV, independent sorting and filtering, fresh AdamW, no checkpoint load."""

import json
from pathlib import Path

import torch

from experiments.bank77 import check, get_original, signature
from experiments.run_bert_base import digest, hash_state
from experiments.transfer77 import FRESH, Classifier, D, cases, start, tokenize
from scripts.review_random77 import read, schedule, sha
from scripts.verify_pulse import authenticate


def run(args, *, reviewer_draw=None):
    _, train, test = get_original(Path.home() / ".cache/erasemap/polyai", False)
    samples = train + test
    x, lens = tokenize([r[0] for r in samples])
    labels = [k for _, k in train]
    target = torch.tensor([k for _, k in samples])
    prefix, pools, order = schedule(labels, lens, args.seed)
    for mode in cases(args.seed, args.series):
        if args.series == "old":
            early = mode == "early"
            pulse = read(D.parent / "random77" / ("early.json" if early else "pulse.json"))
            number = 6771061 if early else 6771052
        else:
            pulse = read(D / "pulse.json")
            number = FRESH
        salt = authenticate(pulse, number) if reviewer_draw is None else reviewer_draw

        def key(j, mode=mode, salt=salt):
            return sha(f"random77/{salt}/{args.seed}/{mode}/{j}".encode()), j

        groups = pools if mode == "topics" else [prefix if mode == "early" else range(len(train))]
        gone = [min(group, key=key) for group in groups]
        steps = [list(filter(lambda i, omit=gone: i not in omit, row)) for row in order]
        first = next(i for i, row in enumerate(steps) if len(row) != len(order[i]))
        offset = 504 if first >= 504 else 0
        cut = offset + 32 * ((first - offset) // 32)
        more = sorted(
            [j for j in prefix if j not in gone],
            key=lambda j: sha(f"continuation/{args.seed}/{j}".encode()),
        )[:32]
        torch.manual_seed(args.seed)
        net = Classifier(args.arch)
        before = [p.detach().clone() for p in net.parameters()]
        adam = torch.optim.AdamW(net.parameters(), lr=0.005, foreach=False)
        report = dict(
            arch=args.arch,
            arm="refit",
            seed=args.seed,
            series=args.series if reviewer_draw is None else "blind",
            mode=mode,
            cut=cut,
            excluded=gone,
            more=more,
            schedule=signature(steps),
            corpus=signature(samples),
            count=sum(p.numel() for p in net.parameters()),
            torch=torch.__version__,
        )
        for n, row in enumerate([*steps, more]):
            if n == cut:
                report["checkpoint"] = hash_state((net, adam))
            if row:
                check(not set(row).intersection(gone), "Deleted text")
                net.train(True)
                torch.manual_seed(args.seed * 100000 + n)
                adam.zero_grad(set_to_none=True)
                scores = net(
                    x.index_select(0, torch.tensor(row))[:, : max(map(lens.__getitem__, row))]
                )
                torch.nn.CrossEntropyLoss()(scores, target[row]).backward()
                adam.step()
            if n == 627:
                report["changed"] = [
                    int((a != b.detach()).sum())
                    for a, b in zip(before, net.parameters(), strict=True)
                ]
            if n >= 627:
                net.eval()
                with torch.no_grad():
                    out = torch.vstack(
                        [net(x[i : i + 64]) for i in range(len(train), len(samples), 64)]
                    )
                pred = torch.argmax(out, dim=-1).tolist()
                report["now" if n == 627 else "next"] = dict(
                    hash_state((net, adam)),
                    logits=digest(out),
                    pred=pred,
                    correct=sum(int(i == j) for i, (_, j) in zip(pred, test, strict=True)),
                )
        with (args.dest / f"{args.series}-{mode}-refit.json").open("x") as f:
            json.dump(report, f, allow_nan=False, separators=(",", ":"))
        print(args.arch, args.seed, mode, cut, report["now"]["correct"], flush=True)


if __name__ == "__main__":
    run(start())
