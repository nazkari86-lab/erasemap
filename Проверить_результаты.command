#!/bin/sh
set -eu
cd "$(dirname "$0")"
export PYTHONPATH="$PWD/src:$PWD"
export PYTHONDONTWRITEBYTECODE=1
python3 -S -m scripts.check_large
python3 -S -m scripts.verify77
python3 -S -m scripts.topics77
python3 -S -m scripts.check_transition77
printf '\nДля выхода нажмите Enter.\n'
read -r unused || true
