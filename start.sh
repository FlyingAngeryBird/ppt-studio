#!/bin/sh
# 启动 PPT Studio 后端（含引擎）
set -e
ROOT="$(cd "$(dirname "$0")" && pwd)"
PORT="${PORT:-7900}"
PY="${PPT_STUDIO_PYTHON:-$ROOT/ppt-master/.venv/bin/python}"
[ -x "$PY" ] || { echo "缺少 venv，请先运行 ./setup.sh"; exit 1; }
echo "PPT Studio → http://127.0.0.1:$PORT"
exec "$PY" "$ROOT/studio/server.py" "$PORT"
