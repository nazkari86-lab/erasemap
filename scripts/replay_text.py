"""Run both pinned language experiments offline and keep new measurements separately."""

import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import mkdtemp

from scripts.text_inputs import CACHE, sources


def run():
    os.environ.update(HF_HUB_OFFLINE="1", TOKENIZERS_PARALLELISM="false")
    sources(CACHE)
    folder = Path(mkdtemp(prefix="run-", dir=CACHE))
    print(f"Отчёты сохранятся в {folder}", flush=True)
    for kind in ("tiny", "mini"):
        out = folder / f"{kind}.json"
        subprocess.run(
            [
                sys.executable,
                "-m",
                "experiments.run_transformers",
                "--model",
                kind,
                "--output",
                str(out),
            ],
            check=True,
        )
        stat = json.loads(out.read_text())["summary"]
        print(
            f"{kind} · Совпало с эталоном {stat['exact_both']} из {stat['trials']}. "
            f"Шагов {stat['repair_steps']} вместо {stat['full_steps']}.",
            flush=True,
        )
    print(folder)
    return folder


if __name__ == "__main__":
    run()
