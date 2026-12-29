#!/usr/bin/env bash
# Ubuntu 24.04 LTS 生产环境一键初始化脚本（以 root 或 sudo 运行）
# 严格遵守 ADR-002：固定目录 /opt/ppt-studio，不使用软链接切换。
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/ppt-studio}"
APP_USER="${APP_USER:-pptstudio}"
BACKUP_DIR="${BACKUP_DIR:-/var/backups/ppt-studio}"

if [ "$(id -u)" -ne 0 ]; then
  echo "请使用 sudo 运行本脚本：sudo bash deploy/setup-ubuntu.sh" >&2
  exit 1
fi

echo "== 1/6 安装基础系统包、Linux 沙箱依赖、中文字体与文档工具 =="
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends \
  ca-certificates curl git gnupg sqlite3 nginx \
  python3 python3-venv python3-pip \
  bubblewrap slirp4netns libseccomp2 uidmap \
  pandoc ffmpeg libreoffice-impress \
  fonts-noto-cjk fonts-noto-cjk-extra fonts-wqy-zenhei fontconfig

fc-cache -fv

echo "== 2/6 安装 Node.js 22 LTS（如未安装或版本低于 20） =="
NEED_NODE=1
if command -v node >/dev/null 2>&1; then
  NODE_MAJOR="$(node -v | sed 's/v\([0-9]*\).*/\1/')"
  [ "$NODE_MAJOR" -ge 20 ] && NEED_NODE=0
fi
if [ "$NEED_NODE" -eq 1 ]; then
  curl -fsSL https://deb.nodesource.com/setup_22.x | bash -
  apt-get install -y nodejs
fi
echo "   Node: $(node -v), npm: $(npm -v)"

echo "== 3/6 配置 Ubuntu 24.04 AppArmor 放行 Bubblewrap 沙箱用户命名空间 =="
if [ -d /etc/apparmor.d ]; then
  cat > /etc/apparmor.d/bwrap-ppt-studio <<'EOF'
abi <abi/4.0>,
include <tunables/global>

profile bwrap-ppt-studio /usr/bin/bwrap flags=(unconfined) {
  userns,
  include if exists <local/bwrap-ppt-studio>
}
EOF
  if command -v apparmor_parser >/dev/null 2>&1; then
    apparmor_parser -r /etc/apparmor.d/bwrap-ppt-studio || true
  fi
fi

echo "== 4/6 创建专用运行用户与备份目录 =="
if ! id -u "$APP_USER" >/dev/null 2>&1; then
  useradd --system --create-home --shell /bin/bash "$APP_USER"
fi
mkdir -p "$BACKUP_DIR" "$APP_DIR/data/db" "$APP_DIR/data/jobs" "$APP_DIR/data/logs"
chown -R "$APP_USER:$APP_USER" "$APP_DIR" "$BACKUP_DIR"
chmod 750 "$BACKUP_DIR"

echo "== 5/6 安装 PPT Studio Python/Node/Playwright Chromium 依赖 =="
su - "$APP_USER" -c "cd '$APP_DIR' && ./setup.sh --with-visual-review"
"$APP_DIR/ppt-master/.venv/bin/python" -m playwright install-deps chromium

echo "== 6/6 安装 systemd 服务（尚未启动，请先补齐 studio/.env） =="
sed "s|/opt/ppt-studio|$APP_DIR|g; s|User=pptstudio|User=$APP_USER|g; s|Group=pptstudio|Group=$APP_USER|g" \
  "$APP_DIR/deploy/ppt-studio.service" > /etc/systemd/system/ppt-studio.service
systemctl daemon-reload
systemctl enable ppt-studio

echo
echo "初始化完成！下一步："
echo "  1) 编辑 $APP_DIR/studio/.env 填入企微配置、模型 API Key 与管理员 userid（chmod 600）"
echo "  2) 复制 $APP_DIR/deploy/nginx-ppt-studio.conf 到 /etc/nginx/sites-available/ppt-studio，改域名与证书后 nginx -t && systemctl reload nginx"
echo "  3) 启动服务：sudo systemctl start ppt-studio"
echo "  4) 本机健康检查：curl -s http://127.0.0.1:7900/api/health"
