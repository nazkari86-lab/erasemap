"""Run a reviewer-owned hidden draw with separate replay and reference processes.

Prepare public data before taking the machine offline. Publish the pin only.
Keep the draw sealed until the review ends. Run all commands on the same host.
"""

import argparse
import json
import os
import platform
import secrets
import sys
from importlib.metadata import version
from pathlib import Path
from types import SimpleNamespace

from scripts.review_diagnosis77 import NEW, compare, digest, need, read, sha

ROOT = Path(__file__).resolve().parents[1]
FILES = (
    "experiments/bank77.py",
    "experiments/random_draw.py",
    "experiments/run_bert_base.py",
    "experiments/transfer77.py",
    "scripts/large_inputs.py",
    "scripts/text_inputs.py",
    "scripts/review_random77.py",
    "scripts/verify_pulse.py",
    "scripts/refit_transfer77.py",
    "scripts/review_diagnosis77.py",
    "scripts/blind_transfer77.py",
    "benchmark/bank77/source.json",
    "benchmark/bank77/lengths.json",
    "benchmark/large_inputs.json",
    "benchmark/text_inputs.json",
    "benchmark/diagnosis77/pulse.json",
    "scripts/verify_plan.py",
    "scripts/blind.py",
    "scripts/heldout_z3.py",
)
ARCHS = ("cnn", "gru")
ARMS = ("repair", "refit")


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def binding(draw):
    digest(draw)
    environment = dict(
        python=platform.python_version(), machine=platform.machine(), system=platform.system()
    )
    for name in ("torch", "transformers", "pyarrow", "tokenizers", "numpy"):
        environment[name] = version(name)
    return sha(
        canonical(
            dict(
                plan="banking77-all-v1",
                draw=draw,
                cases=NEW,
                architectures=ARCHS,
                environment=environment,
                sources={k: sha((ROOT / k).read_bytes()) for k in FILES},
            )
        )
    )


def prepare(folder):
    folder.mkdir(mode=0o700)
    draw = secrets.token_hex(32)
    key = binding(draw)
    with (folder / "draw.txt").open("x") as out:
        print(draw, file=out)
    return key


def unseal(folder, pin):
    digest(pin)
    draw = (folder / "draw.txt").read_text().strip()
    need(binding(draw) == pin, "Draw, program or environment changed")
    return draw


def path_for(arch, seed, mode, arm):
    return f"{arm}/{arch}-{seed}/new-{mode}-{arm}.json"


def frozen(folder, pin, arm):
    need(arm in ARMS, "Unknown arm")
    paths = [path_for(arch, seed, mode, arm) for arch in ARCHS for mode, seed in NEW]
    actual = list((folder / arm).rglob("*.json"))
    need({p.relative_to(folder).as_posix() for p in actual} == set(paths), "Incomplete trial")
    return sha(canonical([pin, arm, {name: sha((folder / name).read_bytes()) for name in paths}]))


def trial(folder, pin, arm):
    draw = unseal(folder, pin)
    need(arm in ARMS, "Unknown arm")
    if arm == "refit":
        from scripts.refit_transfer77 import run
    else:
        from experiments.transfer77 import run
    import torch

    torch.set_num_threads(1)
    torch.set_num_interop_threads(1)
    torch.use_deterministic_algorithms(True)
    (folder / arm).mkdir()
    for arch in ARCHS:
        for seed in (13, 37, 71):
            dest = folder / arm / f"{arch}-{seed}"
            dest.mkdir()
            run(SimpleNamespace(arch=arch, seed=seed, series="new", dest=dest), reviewer_draw=draw)
    unseal(folder, pin)
    return frozen(folder, pin, arm)


def score(folder, pin, repair, refit):
    draw = unseal(folder, pin)
    for arm, expected in zip(ARMS, [repair, refit], strict=True):
        need(frozen(folder, pin, arm) == expected, "Report changed")
    rows = []
    for arch in ARCHS:
        for mode, seed in NEW:
            a, b = (read(folder / path_for(arch, seed, mode, arm)) for arm in ARMS)
            row = compare(arch, platform.system(), "blind", mode, seed, a, b, reviewer_draw=draw)
            rows.append(
                dict(
                    arch=arch,
                    mode=mode,
                    seed=seed,
                    excluded=row[5],
                    checkpoint=row[7],
                    replay=row[8],
                    correct=row[9],
                    stale_diff=row[13],
                )
            )
    return dict(
        pairs=len(rows),
        status="MATCH",
        scope="reviewer_draw_same_host",
        draw=draw,
        commitment=pin,
        repair=repair,
        refit=refit,
        results=rows,
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("phase", choices=("prepare", *ARMS, "score"))
    p.add_argument("folder", type=Path)
    p.add_argument("--pin")
    p.add_argument("--repair")
    p.add_argument("--refit")
    args = p.parse_args()
    if args.phase == "prepare":
        print(prepare(args.folder))
    elif args.phase == "score":
        print(json.dumps(score(args.folder, args.pin, args.repair, args.refit), indent=2))
    else:
        from contextlib import redirect_stdout

        os.environ["TOKENIZERS_PARALLELISM"] = "false"
        with redirect_stdout(sys.stderr):
            result = trial(args.folder, args.pin, args.phase)
        print(result)


if __name__ == "__main__":
    main()
