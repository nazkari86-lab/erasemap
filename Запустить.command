#!/bin/sh
cd "$(dirname "$0")" || exit 1
export PYTHONPATH="$PWD/src:$PWD"
export PYTHONDONTWRITEBYTECODE=1
if [ -x .venv/bin/python ]; then set -- .venv/bin/python; else set -- python3; fi
"$1" -c "import sys;sys.exit(sys.version_info < (3,11))" || { echo "Требуется Python 3.11 или новее"; exit 1; }
exec "$1" -m erasemap.cli live dashboard --open
