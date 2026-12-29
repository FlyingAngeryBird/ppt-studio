#!/usr/bin/env bash
# 每日凌晨自动热备 SQLite 并清理 30 天前过期的中间运行缓存（绝不删除员工成品 ppt-master/projects/）
# 建议加入 root crontab：0 3 * * * /opt/ppt-studio/deploy/backup-and-clean.sh >> /var/log/ppt-studio-backup.log 2>&1
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/ppt-studio}"
BACKUP_ROOT="${BACKUP_ROOT:-/var/backups/ppt-studio}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"
JOB_TMP_DAYS="${JOB_TMP_DAYS:-30}"

TS="$(date +%Y%m%d_%H%M%S)"
DEST="$BACKUP_ROOT/daily-$TS"
mkdir -p "$DEST"

for db in studio.db model-quota.sqlite; do
  if [ -f "$APP_DIR/data/db/$db" ]; then
    sqlite3 "$APP_DIR/data/db/$db" ".backup '$DEST/$db'"
  fi
done

# 仅清理旧的每日备份目录
find "$BACKUP_ROOT" -maxdepth 1 -type d -name "daily-*" -mtime "+$RETENTION_DAYS" -exec rm -rf {} +

# 仅清理超过 30 天未更新的任务运行临时目录 run/，保留 status.json 与成品目录
if [ -d "$APP_DIR/data/jobs" ]; then
  find "$APP_DIR/data/jobs" -mindepth 2 -maxdepth 2 -type d -name "run" -mtime "+$JOB_TMP_DAYS" -exec rm -rf {} +
fi

echo "[$TS] 备份与过期临时目录清理完成 -> $DEST"
