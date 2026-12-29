#!/bin/sh
# macOS 专修：预编译的原生模块与当前 node 签名不一致，会被系统拒载。
# 做法：补上缺失的预编译二进制、清 quarantine、ad-hoc 重签。
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
APP="${DSH_APP:-/Applications/DeepSeek Harness.app}"
UNPACK="$APP/Contents/Resources/app.asar.unpacked/dsh/node_modules"

if [ -d "$UNPACK/node-addon-require-builtin-darwin-arm64/prebuilt" ]; then
  mkdir -p "$HERE/node_modules/node-addon-require-builtin-darwin-arm64/prebuilt"
  cp -f "$UNPACK/node-addon-require-builtin-darwin-arm64/prebuilt/"*.node \
        "$HERE/node_modules/node-addon-require-builtin-darwin-arm64/prebuilt/" 2>/dev/null || true
fi

for f in "$HERE"/node_modules/@koromix/koffi-darwin-arm64/darwin_arm64/koffi.node \
         "$HERE"/node_modules/node-addon-require-builtin-darwin-arm64/prebuilt/*.node; do
  [ -f "$f" ] || continue
  xattr -c "$f" 2>/dev/null || true
  codesign --force --sign - "$f" 2>/dev/null || true
done
echo "mac-fix: 原生模块已处理"
