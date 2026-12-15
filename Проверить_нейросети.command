#!/bin/sh
cd "$(dirname "$0")" || exit 1
export PYTHONPATH="$PWD/src:$PWD"
export PYTHONDONTWRITEBYTECODE=1
export HF_HUB_OFFLINE=1
for python in .venv/bin/python python3; do
  if "$python" -c 'import torch, pyarrow, transformers, safetensors' 2>/dev/null; then
    exec "$python" -m scripts.replay_text
  fi
done
echo 'Для запуска нужны дополнительные библиотеки. См. docs/Нейросети.md.'
exit 1
