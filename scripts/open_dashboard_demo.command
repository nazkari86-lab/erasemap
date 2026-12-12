#!/bin/zsh
set -euo pipefail
cd -- "${0:A:h}/.."

if [[ ! -x .venv/bin/erasemap ]]; then
  print "Устанавливаю EraSeMap в папку проекта…"
  python3 -m venv .venv
  .venv/bin/python -m pip install -e .
fi

print "Открываю EraSeMap. Для остановки нажмите Ctrl+C."
.venv/bin/erasemap workspace dashboard-demo --open
