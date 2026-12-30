"""Paired full-model trials for the previously committed random77 protocol.

The original bank77 trainer is content-pinned by its audit. Reuse its inputs,
topology, schedule and hashing here without changing that archived experiment.
"""

import argparse
import copy
import json
import platform
import time
from pathlib import Path

import torch
import transformers
from torch import nn

from experiments.bank77 import (
    PINS,
    SIZE,
    N,
    Network,
    batches,
    check,
    from_parquet,
    get_original,
    layout,
    sha,
    signature,
)
from experiments.random_draw import EARLY_ROUND, MODES, ROUND, SEEDS, choose, rollback
from experiments.run_bert_base import digest, hash_state, model_hash
from scripts.large_inputs import ROOT, load_model, verify
from scripts.verify_pulse import authenticate

D = ROOT / "benchmark/random77"


def run(seed, mode, arm, folder, *, fresh=None):
    draw, pulse, protocol = (
        (EARLY_ROUND, "early.json", "early.md")
        if mode == "early"
        else (ROUND, "pulse.json", "protocol.md")
    )
    source = D
    if fresh:
        check(fresh in ("bert", "roberta"), "Unknown transfer model")
        source = D.parent / "diagnosis77"
        draw, pulse, protocol = 6773120, "pulse.json", "large.md"
    randomness = authenticate(json.loads((source / pulse).read_bytes()), draw)
    pins = verify({"bank"} if fresh == "roberta" else {"bank", "bert"})
    names, train, test = get_original(folder, False) if arm == "refit" else from_parquet()
    check(len(train) == 10003 and len(test) == 3080 and len(names) == N, "Data size")
    check(not {r[0] for r in train} & {r[0] for r in test}, "Identical texts")
    check([y for _, y in test].count(0) == 40, "Test support")
    if fresh == "roberta":
        from experiments.large_transfer77 import PINS as files
        from experiments.large_transfer77 import RobertaClassifier, roberta

        base, tok = roberta()
        pins.update({"roberta/" + k: v[0] for k, v in files.items()})
        classifier, size, tensors, pad = RobertaClassifier, 124114253, 199, 1
    else:
        base, tok = load_model("bert")
        classifier, size, tensors, pad = Network, SIZE, 201, 0
    torch.manual_seed(seed)
    model = classifier(base)
    params = sum(p.numel() for p in model.parameters() if p.requires_grad)
    check(params == size and all(p.requires_grad for p in model.parameters()), "Model size")
    check(all(p.data_ptr() % 64 == 0 for p in model.parameters()), "Inconsistent CPU layout")
    initial = model_hash(model)
    original_weights = [p.detach().clone() for p in model.parameters()]
    pair = (model, torch.optim.AdamW(model.parameters(), lr=4e-5, foreach=False))
    rows = train + test
    ids = tok([t for t, _ in rows], return_attention_mask=False, truncation=False)["input_ids"]
    lengths = list(map(len, ids))
    check(max(lengths) <= 512, "Sequence too long")
    x = nn.utils.rnn.pad_sequence(
        [torch.tensor(r) for r in ids], batch_first=True, padding_value=pad
    )
    y = torch.tensor([c for _, c in rows])

    def overlap(features):
        known = set(features[: len(train)])
        return [i for i, f in enumerate(features[len(train) :]) if f in known]

    norm = overlap([" ".join(t.casefold().split()) for t, _ in rows])
    token = overlap(list(map(tuple, ids)))
    a, b, _ = layout(train, seed)
    forget = choose([y for _, y in train], randomness, seed, mode, prefix=a)
    drop = set(forget)

    grouping = json.loads((D.parent / "bank77/lengths.json").read_bytes()) if fresh else lengths
    prefix = batches(a, grouping, seed)
    suffix = batches(b, grouping, seed + 1)
    whole = prefix + suffix
    clean = [[i for i in row if i not in drop] for row in whole]
    first, cut = rollback(whole, drop)
    more = sorted(
        (i for i in a if i not in drop), key=lambda i: sha(f"continuation/{seed}/{i}".encode())
    )[:32]
    check(
        len(whole) == 628
        and len(prefix) == 504
        and whole[:cut] == clean[:cut]
        and sorted(i for row in clean for i in row)
        == sorted([j for j in a + b if j not in drop] * 2)
        and len(more) == 32
        and not drop.intersection(more),
        "Exposure mismatch",
    )
    print(mode, arm, seed, "first index", first, "rollback", cut, flush=True)
    result = dict(
        arm=arm,
        mode=mode,
        seed=seed,
        environment=dict(
            torch=torch.__version__,
            transformers=transformers.__version__,
            machine=platform.machine(),
            python=platform.python_version(),
        ),
        common=dict(
            pins=pins,
            round=draw,
            randomness=randomness,
            first=first,
            cut=cut,
            empty=[i for i, batch in enumerate(clean) if not batch],
            in_prefix=len(drop.intersection(a)),
            old_schedule=signature(whole),
            draw_code=sha((ROOT / "experiments/random_draw.py").read_bytes()),
            original_trainer=sha((ROOT / "experiments/bank77.py").read_bytes()),
            code=sha(Path(__file__).read_bytes()),
            protocol=sha((source / protocol).read_bytes()),
            original=PINS,
            corpus=signature(rows),
            names=names,
            labels=[c for _, c in test],
            train_counts=[sum(label == c for _, label in train) for c in range(N)],
            excluded=forget,
            overlap_norm=norm,
            overlap_ids=token,
            train=len(train),
            test=len(test),
            prefix=len(a),
            suffix=len(b),
            prefix_steps=len(prefix),
            suffix_steps=len(suffix),
            max_tokens=max(lengths),
            tokens=signature(ids),
            schedule=signature(clean),
            continuation=more,
            trainable=params,
            init=signature(initial),
        ),
    )

    def step(pair, idx, number):
        m, opt = pair
        m.train()
        torch.manual_seed(100000 * seed + number)
        warm = len(whole) // 10
        rate = (
            4e-5 * min((number + 1) / warm, (len(whole) - number) / (len(whole) - warm))
            if number < len(whole)
            else 2e-5
        )
        opt.param_groups[0]["lr"] = rate
        opt.zero_grad(set_to_none=True)
        z = x[idx, : max(lengths[i] for i in idx)]
        loss = nn.functional.cross_entropy(m(z, z.ne(pad).long()), y[idx])
        check(torch.isfinite(loss).item(), "Invalid loss")
        loss.backward()
        opt.step()
        opt.zero_grad(set_to_none=True)
        return loss.item()

    def fit(pair, schedule, start, end):
        now = time.perf_counter()
        for n in range(start, end):
            if not schedule[n]:
                continue
            loss = step(pair, schedule[n], n)
            if n % 25 == 0 or n == end - 1:
                print(
                    seed,
                    arm,
                    n + 1,
                    end,
                    "loss",
                    round(loss, 4),
                    "seconds",
                    round(time.perf_counter() - now, 2),
                    flush=True,
                )
        return dict(
            steps=sum(bool(row) for row in schedule[start:end]),
            seconds=round(time.perf_counter() - now, 5),
            exposures=sum(map(len, schedule[start:end])),
        )

    @torch.no_grad()
    def observe(pair):
        m, opt = pair
        m.eval()
        order = sorted(range(len(train), len(rows)), key=lengths.__getitem__)
        out = torch.empty(len(test), N)
        for i in range(0, len(order), 64):
            idx = order[i : i + 64]
            z = x[idx, : max(lengths[j] for j in idx)]
            out[[j - len(train) for j in idx]] = m(z, z.ne(pad).long())
        pred = out.argmax(1)
        check(len(opt.state) == tensors, "Inactive parameters")
        report = dict(
            hash_state(pair),
            logits=digest(out),
            pred=pred.tolist(),
            correct=int((pred == y[len(train) :]).sum()),
        )
        print(arm, seed, "correct", report["correct"], flush=True)
        return report, out

    def coverage(pair, schedule):
        m, o = pair
        counts = [
            int(torch.count_nonzero(p.detach() != q))
            for p, q in zip(m.parameters(), original_weights, strict=True)
        ]
        check(
            len(counts) == tensors
            and min(counts) > 0
            and all(int(s["step"]) == sum(map(bool, schedule)) for s in o.state.values()),
            "Frozen parameters",
        )
        return dict(changed=sum(counts), tensors=len(counts), layers=len(m.base.encoder.layer))

    print(arm, seed, params, len(a), len(b), len(whole), len(norm), len(token), flush=True)

    if arm == "repair":
        result["prefix_cost"] = fit(pair, whole, 0, cut)
        result["checkpoint"] = hash_state(pair)
        repaired = copy.deepcopy(pair)
        result["old_cost"] = fit(pair, whole, cut, len(whole))
        result["original"], _ = observe(pair)
        result["base_coverage"] = coverage(pair, whole)
        result["fit"] = fit(repaired, clean, cut, len(whole))
    else:
        result["prefix_cost"] = fit(pair, clean, 0, cut)
        result["checkpoint"] = hash_state(pair)
        repaired = pair
        result["fit"] = fit(repaired, clean, cut, len(whole))
    result["coverage"] = coverage(repaired, clean)
    result["now"], scores = observe(repaired)
    if arm == "repair":
        pair[0].load_state_dict(repaired[0].state_dict())
        result["stale_now"], stale = observe(pair)
        check(torch.equal(scores, stale), "Weight control")
        step(pair, more, len(whole))
        result["stale_next"], bad = observe(pair)
    step(repaired, more, len(whole))
    result["next"], future = observe(repaired)
    if arm == "repair":
        result["stale_gap"] = float((bad - future).abs().max())
    return result


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, choices=SEEDS, required=True)
    ap.add_argument("--arm", choices=["refit", "repair"], required=True)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--original", type=Path, default=Path.home() / ".cache/erasemap/polyai")
    ap.add_argument("--mode", choices=MODES, required=True)
    args = ap.parse_args()
    torch.set_num_threads(4)
    torch.use_deterministic_algorithms(True)
    check(not args.output.exists(), "New file required")
    with args.output.open("x") as dest:
        json.dump(
            run(args.seed, args.mode, args.arm, args.original),
            dest,
            allow_nan=False,
            separators=(",", ":"),
        )
        dest.write("\n")
