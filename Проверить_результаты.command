#!/bin/sh
set -eu
cd "$(dirname "$0")"
export PYTHONPATH="$PWD/src:$PWD"
export PYTHONDONTWRITEBYTECODE=1
python3 -S -m scripts.check_large
printf '\nДля выхода нажмите Enter.\n'
read -r unused || true
