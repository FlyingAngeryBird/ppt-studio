#!/bin/sh
# 一键安装依赖。macOS / Linux 通用。
set -e
ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"

VISUAL_REVIEW=0
case "$#:${1-}" in
  0:) ;;
  1:--with-visual-review) VISUAL_REVIEW=1 ;;
  1:-h|1:--help)
    echo "用法: ./setup.sh [--with-visual-review]"
    echo "--with-visual-review 安装视觉巡检用的 Playwright 和 Chromium，并验证可以渲染"
    exit 0 ;;
  *) echo "用法: ./setup.sh [--with-visual-review]" >&2; exit 2 ;;
esac

echo "== 1/3 Python 依赖（PPT Master 脚本） =="
PY=""
for c in python3.13 python3.12 python3.11 python3.10; do
  command -v $c >/dev/null 2>&1 && PY=$(command -v $c) && break
done
[ -z "$PY" ] && { echo "需要 Python 3.10–3.14，未找到"; exit 1; }
echo "   使用 $($PY -V)"
set -- -r ppt-master/requirements.txt "rapidocr>=3.0"
if [ "$VISUAL_REVIEW" -eq 1 ]; then
  set -- "$@" playwright
fi
if command -v uv >/dev/null 2>&1; then
  uv venv --python "$PY" ppt-master/.venv
  uv pip install --python ppt-master/.venv/bin/python "$@"
else
  "$PY" -m venv ppt-master/.venv
  ppt-master/.venv/bin/pip install "$@"
fi
echo "   预热本地 OCR 模型权重（RapidOCR）"
ppt-master/.venv/bin/python -c "from rapidocr import RapidOCR; RapidOCR()" || echo "   跳过：OCR 模型预热未完成，将在首次图片转 PPT 时按需下载"

if [ "$VISUAL_REVIEW" -eq 1 ]; then
  echo "   安装并验证视觉巡检用的 Chromium"
  ppt-master/.venv/bin/python -m playwright install chromium
  ppt-master/.venv/bin/python - <<'PY'
from playwright.sync_api import sync_playwright

with sync_playwright() as playwright:
    browser = playwright.chromium.launch()
    try:
        page = browser.new_page(viewport={"width": 320, "height": 180})
        page.set_content("<h1>PPT Studio</h1>")
        if not page.screenshot():
            raise RuntimeError("Chromium 没有生成可用截图。")
    finally:
        browser.close()
PY
fi

echo "== 2/3 引擎 CLI（DeepSeek Harness） =="
if command -v node >/dev/null 2>&1 && [ "$(node -v | sed 's/v\([0-9]*\).*/\1/')" -ge 20 ]; then
  # --ignore-scripts：koffi 的预编译二进制在 macOS 上会因签名被拒，改为手动处理
  ( cd engine && npm i @deepseek-ai/dsh@0.2.2-rc.5 --ignore-scripts --no-audit --no-fund )
  if [ "$(uname -s)" = "Darwin" ]; then
    echo "   macOS：修补原生模块签名"
    sh engine/mac-fix.sh
  fi
else
  echo "   跳过：未找到 Node 20+，引擎将无法启动"
fi

echo "== 3/3 配置文件 =="
[ -f studio/.env ] || cp studio/.env.example studio/.env && echo "   已生成 studio/.env，请填入 API key"
[ -f engine/.dsh-home/.env ] || { mkdir -p engine/.dsh-home; cp studio/.env.example engine/.dsh-home/.env; echo "   已生成 engine/.dsh-home/.env（模型密钥放这里）"; }

echo
echo "完成。下一步："
echo "  1) 编辑 studio/.env 和 engine/.dsh-home/.env 填入密钥"
echo "  2) ./start.sh"
