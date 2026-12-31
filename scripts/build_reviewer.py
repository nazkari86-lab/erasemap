"""Assemble the two offline reviews from tracked data, without a previous release."""

from argparse import ArgumentParser
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]


def contents():
    prices = (ROOT / "docs/Проверка_цен.md").read_text(encoding="utf-8")
    prices = (
        prices.replace("../scripts/review77.py", "review77.py")
        .replace("../benchmark/review77/", "")
        .replace("../benchmark/", "benchmark/")
        .replace("> report.json", "> checked.json")
    )
    guide = (
        "# Проверка EraSeMap без сети\n\n"
        "Для проверки размещения копий откройте [инструкцию](domains/README.md). "
        "Из папки Review выполните\n\n"
        "```sh\npython3 -IS domains/domain_review.py archive domains/review\n```\n\n"
        "Ниже описана отдельная проверка обновления поисковой выдачи.\n\n"
    )
    yield "README.md", (guide + prices).encode()
    yield "LICENSE", (ROOT / "LICENSE").read_bytes()
    yield "review77.py", (ROOT / "scripts/review77.py").read_bytes()
    for name in ("cases.json", "plans.json", "report.json"):
        yield name, (ROOT / "benchmark/review77" / name).read_bytes()
    for name in ("benchmark/confirm77/forecast.json", "benchmark/history/forecast.json"):
        yield name, (ROOT / name).read_bytes()
    yield "domains/README.md", (ROOT / "docs/Проверка_зон.md").read_bytes()
    for name in ("domain_review.py", "domain_oracle.py"):
        yield "domains/" + name, (ROOT / "scripts" / name).read_bytes()
    base = ROOT / "benchmark/domains/review"
    yield "domains/review/index.json", (base / "index.json").read_bytes()
    for folder in sorted(base.iterdir()):
        if folder.is_dir() and folder.name.isdecimal():
            for name in ("cases.json", "reply.json", "report.json"):
                yield f"domains/review/{folder.name}/{name}", (folder / name).read_bytes()


def build(path):
    with ZipFile(path, "x") as out:
        for name, data in contents():
            entry = ZipInfo("Review/" + name)
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            out.writestr(entry, data, compress_type=ZIP_DEFLATED)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    build(parser.parse_args().output)
