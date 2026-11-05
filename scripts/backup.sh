#!/usr/bin/env bash
# ============================================================
# POI 云图 · 数据库逻辑备份（容灾 / 可恢复性）
#
# 用法：./scripts/backup.sh
# 输出：backups/poi_YYYYmmdd_HHMMSS.sql.gz（自动保留最近 7 份）
# 可挂 crontab 实现定时备份，例如每天 03:00：
#   0 3 * * * cd /root/message-hub && ./scripts/backup.sh >> backups/backup.log 2>&1
# ============================================================
set -euo pipefail
cd "$(dirname "$0")/.."

mkdir -p backups
TS=$(date +%Y%m%d_%H%M%S)
FILE="backups/poi_${TS}.sql.gz"
DB_USER="${POSTGRES_USER:-postgres}"
DB_NAME="${POSTGRES_DB:-messagehub}"

echo "📦 备份 $DB_NAME → $FILE"
if docker compose exec -T db pg_dump -U "$DB_USER" -d "$DB_NAME" \
     --clean --if-exists --no-owner --no-privileges 2>/dev/null | gzip > "$FILE"; then
  # gzip 成功不代表 pg_dump 成功，再校验文件头部
  if ! gunzip -t "$FILE" 2>/dev/null; then
    echo "❌ 备份文件校验失败，已删除不完整文件"; rm -f "$FILE"; exit 1
  fi
  echo "✅ 备份完成：$FILE（$(du -h "$FILE" | cut -f1)）"
else
  echo "❌ pg_dump 执行失败（db 容器是否在运行？）"; rm -f "$FILE"; exit 1
fi

# 只保留最近 7 份，避免磁盘被备份占满
COUNT=$(find backups -maxdepth 1 -name 'poi_*.sql.gz' | wc -l)
if [ "$COUNT" -gt 7 ]; then
  find backups -maxdepth 1 -name 'poi_*.sql.gz' -printf '%T@ %p\n' \
    | sort -n | head -n "$((COUNT - 7))" | cut -d' ' -f2- \
    | while read -r old; do rm -f "$old"; echo "🧹 清理旧备份：$old"; done
fi
