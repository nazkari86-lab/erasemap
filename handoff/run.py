"""Install the bundled wheels without internet access and open the demo."""

from __future__ import annotations

import argparse
import os
import platform
import subprocess
import sys
import sysconfig
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ENVIRONMENT = ROOT / ".venv"
INTERPRETER = ENVIRONMENT / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")


def install() -> None:
    architecture = {"aarch64": "arm64", "arm64": "arm64", "amd64": "x64", "x86_64": "x64"}
    system = {"darwin": "mac", "linux": "linux", "win32": "windows"}
    target = f"{system.get(sys.platform)}-{architecture.get(platform.machine().lower())}"
    version = f"{sys.version_info.major}.{sys.version_info.minor}"
    wheels = ROOT / "wheelhouse" / target
    supported = (
        sys.implementation.name == "cpython"
        and (3, 11) <= sys.version_info[:2] <= (3, 14)
        and not sysconfig.get_config_var("Py_GIL_DISABLED")
    )
    if not supported or not wheels.is_dir():
        raise ValueError(
            f"Нет офлайн-пакетов для {target}, Python {version}. "
            "Откройте START-HERE.txt."
        )
    (project,) = (ROOT / "wheelhouse").glob("erasemap-*.whl")
    config = ENVIRONMENT / "pyvenv.cfg"
    if config.exists() and f"version = {version}." not in config.read_text(encoding="utf-8"):
        raise ValueError("Папка .venv создана другой версией Python. Распакуйте ZIP в новую папку.")
    if not INTERPRETER.is_file():
        # Resolve symlinks before venv records the base interpreter location.
        subprocess.run(
            [str(Path(sys.executable).resolve()), "-m", "venv", str(ENVIRONMENT)], check=True
        )
    # Discard settings from the host that could add an index, requirements, or remote wheels.
    environment = {key: value for key, value in os.environ.items() if not key.startswith("PIP_")}
    environment["PIP_CONFIG_FILE"] = os.devnull
    subprocess.run(
        [str(INTERPRETER), "-m", "pip", "install", "--disable-pip-version-check",
         "--no-index", "--only-binary=:all:", "--find-links", str(wheels), str(project)],
        env=environment,
        check=True,
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--install-only", action="store_true")
    parser.add_argument("--no-open", action="store_true")
    args = parser.parse_args()
    try:
        install()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"Ошибка запуска EraSeMap. {error}", file=sys.stderr)
        return 1
    if args.install_only:
        return 0
    options = [] if args.no_open else ["--open"]
    return subprocess.call(
        [str(INTERPRETER), "-m", "erasemap.cli", "workspace", "dashboard-demo", *options],
        cwd=ROOT,
    )


if __name__ == "__main__":
    raise SystemExit(main())
