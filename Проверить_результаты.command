#!/bin/sh
cd "$(dirname "$0")" || exit 1
if [ -x .venv/bin/python ]; then set -- .venv/bin/python; else set -- python3; fi
"$1" -I -S -X utf8 scripts/check_results.py
result=$?
if [ -t 0 ]; then
  printf '\nДля выхода нажмите Enter.\n'
  read -r unused || true
fi
exit "$result"
