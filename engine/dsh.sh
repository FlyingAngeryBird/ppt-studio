#!/bin/sh
# dsh 引擎启动器：优先使用显式配置或桌面运行时，再尝试系统 Node。
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
export DSH_HOME="${PPT_STUDIO_DSH_HOME:-${DSH_HOME:-$HERE/.dsh-home}}"
MODULES="${PPT_STUDIO_DSH_MODULES:-$HERE/node_modules}"

if [ -n "$PPT_STUDIO_DSH_NODE" ] && [ -x "$PPT_STUDIO_DSH_NODE" ]; then
  export ELECTRON_RUN_AS_NODE=1
  exec "$PPT_STUDIO_DSH_NODE" "$MODULES/@deepseek-ai/dsh/lib/bin.js" "$@"
fi

if [ -n "$DSH_NODE_EXECUTABLE" ] && [ -x "$DSH_NODE_EXECUTABLE" ]; then
  export ELECTRON_RUN_AS_NODE=1                     # macOS：用桌面 App 内置的 node
  exec "$DSH_NODE_EXECUTABLE" "$MODULES/@deepseek-ai/dsh/lib/bin.js" "$@"
fi

# The desktop runtime supplies the native macOS bindings bundled with Harness.
if [ "$(uname -s)" = "Darwin" ]; then
  for runtime in "/Applications/DeepSeek Harness.app/Contents/MacOS/DeepSeek Harness"                  "$HOME/Applications/DeepSeek Harness.app/Contents/MacOS/DeepSeek Harness"; do
    if [ -x "$runtime" ]; then
      export ELECTRON_RUN_AS_NODE=1
      exec "$runtime" "$MODULES/@deepseek-ai/dsh/lib/bin.js" "$@"
    fi
  done
fi

if [ -x "$MODULES/.bin/dsh" ]; then
  exec "$MODULES/.bin/dsh" "$@"           # Linux / 普通 node 安装
fi

if command -v node >/dev/null 2>&1; then
  exec node "$MODULES/@deepseek-ai/dsh/lib/bin.js" "$@"
fi

echo "dsh.sh: 找不到可用的 node，请先运行 ./setup.sh" >&2
exit 1
