#!/bin/zsh
# macOS launcher for the shared-dialogue workbench (port 8766).
# Mirrors start-windows.cmd: reuse an existing virtual environment, keep runtime
# data in the personal data directory, and never write bytecode into the project.
cd "$(dirname "$0")" || exit 1

PY=""
for candidate in "${VENV:+$VENV/bin/python}" ".venv/bin/python" "../woz-audio/.venv/bin/python" "../../.venv-mac/bin/python"; do
  if [ -n "$candidate" ] && [ -x "$candidate" ]; then
    PY="$candidate"
    break
  fi
done

if [ -z "$PY" ]; then
  echo "未找到 Python 环境。请先按 INSTALL-MAC.md 建立 .venv，或设置 VENV=环境目录。"
  read -r "?按回车退出"
  exit 1
fi

exec "$PY" -B -X utf8 run.py --mode workshop --mac-panel --port "${PORT:-8766}" "$@"
