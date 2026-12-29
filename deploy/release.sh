#!/usr/bin/env bash
# PPT Studio 安全发版脚本：排空在跑任务 -> 热备 SQLite -> 原地切 Tag -> 按需装依赖 -> 重启自检 -> 失败自动回滚
# 用法：sudo /opt/ppt-studio/deploy/release.sh v1.1.0
set -euo pipefail

TARGET_REF="${1:-}"
APP_DIR="${APP_DIR:-/opt/ppt-studio}"
APP_USER="${APP_USER:-pptstudio}"
SERVICE_NAME="${SERVICE_NAME:-ppt-studio}"
PORT="${PORT:-7900}"
BACKUP_ROOT="${BACKUP_ROOT:-/var/backups/ppt-studio}"
DRAIN_TIMEOUT="${DRAIN_TIMEOUT:-600}"

if ! [[ "$TARGET_REF" =~ ^[a-zA-Z0-9][a-zA-Z0-9._/-]*$ && "$DRAIN_TIMEOUT" =~ ^[0-9]+$ ]]; then
  echo "用法：sudo $0 <git-tag-or-commit>" >&2
  exit 2
fi
if [ "$(id -u)" -ne 0 ]; then
  echo "请使用 sudo 运行本脚本。" >&2
  exit 1
fi

run_as_app() {
  su - "$APP_USER" -c "cd '$APP_DIR' && $*"
}

health_check() {
  curl -fsS --noproxy '*' --max-time 3 "http://127.0.0.1:$PORT/api/health" 2>/dev/null
}

# A failed request, missing field or non-integer is never an idle queue.
queue_count() {
  health_check | "$APP_DIR/ppt-master/.venv/bin/python" -I -c '
import json, sys
data = json.load(sys.stdin)
queue = data["queue"]
if data["ok"] is not True or data["storage"] != "sqlite" or queue["alive"] is not True:
    sys.exit("服务或任务队列不可用")
counts = [queue["running"], queue["pending"]]
if not all(type(n) is int and n >= 0 for n in counts):
    sys.exit("队列计数无效")
# Only accept the legacy shape if the same process advertised it before USR1.
phase = sys.argv[1]
if phase == "drain" and "draining" not in data:
    sys.exit("排空确认字段缺失")
if "draining" in data and (type(data["draining"]) is not bool or
        (phase != "probe" and data["draining"] != (phase != "ready"))):
    sys.exit("服务维护状态不符合预期")
if phase == "probe":
    print("drain" if "draining" in data else "legacy")
else:
    print(sum(counts))
' "$1"
}

restart_healthy() {
  systemctl restart "$SERVICE_NAME" || return 1
  for i in $(seq 1 20); do
    if queue_count ready >/dev/null 2>&1; then
      return 0
    fi
    sleep 1
  done
  return 1
}

sha_of() {
  [ -f "$1" ] && sha256sum "$1" | awk '{print $1}' || echo "missing"
}

echo "== 1/7 校验仓库状态与目标版本 ($TARGET_REF) =="
run_as_app "git fetch --tags origin"
PREV_REF="$(run_as_app "git rev-parse --verify HEAD")"
TARGET_SHA="$(run_as_app "git rev-parse --verify '${TARGET_REF}^{commit}'")"
echo "   当前版本：$PREV_REF"
echo "   目标版本：$TARGET_REF ($TARGET_SHA)"

TRACKED="$(run_as_app "git status --porcelain --untracked-files=no")"
if [ -n "$TRACKED" ]; then
  echo "错误：生产目录存在未提交的代码改动，请先核查后再发布。" >&2
  exit 1
fi

REQ_BEFORE="$(sha_of "$APP_DIR/ppt-master/requirements.txt")"
PKG_BEFORE="$(sha_of "$APP_DIR/engine/package.json")"

echo "== 2/7 排空运行中和等待中的任务 =="
STATE="$(systemctl show --property=ActiveState --value "$SERVICE_NAME")"
DB_DIR="${PPT_STUDIO_DATA_DIR:-$APP_DIR/data}/db"
STUDIO_DB="${PPT_STUDIO_DB:-$DB_DIR/studio.db}"
QUOTA_DB="${PPT_STUDIO_QUOTA_DB:-$DB_DIR/model-quota.sqlite}"
if [ "$STATE" = active ]; then
  [ -s "$STUDIO_DB" ] || { echo "找不到运行中的主数据库，请核对备份路径。" >&2; exit 1; }
  MAIN_PID="$(systemctl show --property=MainPID --value "$SERVICE_NAME")"
  [[ "$MAIN_PID" =~ ^[1-9][0-9]*$ ]] || { echo "无法确认服务主进程。" >&2; exit 1; }
  DRAIN_MODE="$(queue_count probe)" || { echo "无法核实队列，未启动排空。" >&2; exit 1; }
  systemctl kill --kill-whom=main --signal=USR1 "$SERVICE_NAME"
  trap 'echo "发布中止。原服务可能仍在排空，请核实后在管理后台恢复接单。" >&2' EXIT
  STARTED=$SECONDS
  while true; do
    COUNT="$(queue_count "$DRAIN_MODE")" || { echo "无法核实任务状态，停止发版。" >&2; exit 1; }
    if [ "$COUNT" = 0 ]; then
      break
    fi
    if [ "$((SECONDS - STARTED))" -ge "$DRAIN_TIMEOUT" ]; then
      echo "等待超时，仍有 $COUNT 个运行中或排队任务，停止发版。" >&2
      exit 1
    fi
    echo "   仍有 $COUNT 个运行中或排队任务，等待 5 秒..."
    sleep 5
  done
elif [ "$STATE" != inactive ]; then
  echo "无法确认服务状态，停止发版。" >&2
  exit 1
fi

echo "== 3/7 发版前在线热备数据库 =="
mkdir -p "$BACKUP_ROOT"
SNAP_DIR="$(mktemp -d "$BACKUP_ROOT/pre-$(date +%Y%m%d_%H%M%S)-XXXXXX")"
backup_db() {
  local source="$1" dest="$SNAP_DIR/$2"
  sqlite3 -readonly "$source" ".backup '$dest'"
  [ "$(sqlite3 -readonly "$dest" 'PRAGMA quick_check;')" = ok ] || {
    echo "备份完整性检查失败，停止发版。" >&2
    exit 1
  }
}
if [ "$STATE" = active ] || [ -f "$STUDIO_DB" ]; then
  backup_db "$STUDIO_DB" studio.db
fi
if [ -f "$QUOTA_DB" ]; then
  backup_db "$QUOTA_DB" model-quota.sqlite
fi
echo "$PREV_REF" > "$SNAP_DIR/previous_ref.txt"
echo "   已备份至：$SNAP_DIR"

# A service restart or new work during backup invalidates the earlier observation.
[ "$(systemctl show --property=ActiveState --value "$SERVICE_NAME")" = "$STATE" ] || exit 1
if [ "$STATE" = active ]; then
  [ "$(systemctl show --property=MainPID --value "$SERVICE_NAME")" = "$MAIN_PID" ] || exit 1
  COUNT="$(queue_count "$DRAIN_MODE")" || exit 1
  [ "$COUNT" = 0 ] || { echo "备份后队列非空，停止发版。" >&2; exit 1; }
fi

echo "== 4/7 原地切换代码至 $TARGET_REF（保留所有作品、上传与配置） =="
run_as_app "git checkout --detach '$TARGET_SHA'"

echo "== 5/7 检查依赖变化并按需增量更新 =="
REQ_AFTER="$(sha_of "$APP_DIR/ppt-master/requirements.txt")"
PKG_AFTER="$(sha_of "$APP_DIR/engine/package.json")"
if [ "$REQ_BEFORE" != "$REQ_AFTER" ]; then
  echo "   检测到 Python 依赖变化，更新 venv..."
  run_as_app "ppt-master/.venv/bin/pip install -r ppt-master/requirements.txt"
fi
if [ "$PKG_BEFORE" != "$PKG_AFTER" ]; then
  echo "   检测到引擎 Node 依赖变化，更新 engine/node_modules..."
  run_as_app "cd engine && npm ci --ignore-scripts --no-audit --no-fund || npm install --ignore-scripts --no-audit --no-fund"
fi

echo "== 6/7 重启服务并执行健康自检 =="
trap - EXIT
if ! restart_healthy; then
  echo "新版本启动或健康检查失败，自动回滚至 $PREV_REF。" >&2
  run_as_app "git checkout --detach '$PREV_REF'"
  if ! restart_healthy; then
    echo "旧版本未通过健康检查，需要人工恢复。" >&2
    exit 1
  fi
  echo "已回滚至 $PREV_REF 并通过健康检查。" >&2
  exit 1
fi

echo "== 7/7 发布成功！当前在线版本：$TARGET_REF ($TARGET_SHA) =="
