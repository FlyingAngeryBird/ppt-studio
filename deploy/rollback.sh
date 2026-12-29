#!/usr/bin/env bash
# PPT Studio 秒级回滚脚本
# 用法：sudo /opt/ppt-studio/deploy/rollback.sh v1.1.0
set -euo pipefail

TARGET_REF="${1:-}"
APP_DIR="${APP_DIR:-/opt/ppt-studio}"
APP_USER="${APP_USER:-pptstudio}"
SERVICE_NAME="${SERVICE_NAME:-ppt-studio}"
PORT="${PORT:-7900}"
BACKUP_ROOT="${BACKUP_ROOT:-/var/backups/ppt-studio}"

if [ -z "$TARGET_REF" ]; then
  echo "用法：sudo $0 <历史 tag 或 commit>" >&2
  exit 2
fi
if [ "$(id -u)" -ne 0 ]; then
  echo "请使用 sudo 运行本脚本。" >&2
  exit 1
fi

run_as_app() {
  su - "$APP_USER" -c "cd '$APP_DIR' && $*"
}

echo "== 1/4 备份当前数据库状态 =="
TS="$(date +%Y%m%d_%H%M%S)"
SNAP_DIR="$BACKUP_ROOT/rollback-to-${TARGET_REF//\//_}-$TS"
mkdir -p "$SNAP_DIR"
for db in studio.db model-quota.sqlite; do
  if [ -f "$APP_DIR/data/db/$db" ]; then
    sqlite3 "$APP_DIR/data/db/$db" ".backup '$SNAP_DIR/$db'"
  fi
done

echo "== 2/4 切换代码至 $TARGET_REF =="
TARGET_SHA="$(run_as_app "git rev-parse --verify '${TARGET_REF}^{commit}'")"
run_as_app "git checkout --detach '$TARGET_SHA'"

echo "== 3/4 重启服务 =="
systemctl restart "$SERVICE_NAME"

echo "== 4/4 健康自检 =="
for i in $(seq 1 20); do
  if curl -fsS --max-time 3 "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1; then
    echo "回滚成功！当前版本：$TARGET_REF ($TARGET_SHA)"
    exit 0
  fi
  sleep 1
done

echo "回滚后健康检查未通过，请立刻查看日志：journalctl -u $SERVICE_NAME -n 60" >&2
exit 1
