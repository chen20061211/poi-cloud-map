#!/usr/bin/env bash
# ============================================================
# POI 云图 · 从逻辑备份恢复数据库（容灾演练）
#
# 用法：./scripts/restore.sh backups/poi_YYYYmmdd_HHMMSS.sql.gz
# 警告：会覆盖当前数据库全部业务数据，执行前请再跑一次 backup.sh
# ============================================================
set -euo pipefail
cd "$(dirname "$0")/.."

FILE="${1:-}"
if [ -z "$FILE" ]; then
  echo "用法：./scripts/restore.sh <备份文件.sql.gz>"
  echo "可用备份："
  find backups -maxdepth 1 -name 'poi_*.sql.gz' -printf '%TY-%Tm-%Td %TH:%TM  %p\n' 2>/dev/null | sort -r
  exit 1
fi
if [ ! -f "$FILE" ]; then
  echo "❌ 备份文件不存在：$FILE"; exit 1
fi
if ! gunzip -t "$FILE" 2>/dev/null; then
  echo "❌ 备份文件损坏，拒绝恢复"; exit 1
fi

echo "⚠️  即将用 $FILE 覆盖当前数据库，所有现有业务数据将丢失！"
echo "    建议先执行 ./scripts/backup.sh 保存当前状态。10 秒内按 Ctrl+C 取消..."
sleep 10

DB_USER="${POSTGRES_USER:-postgres}"
DB_NAME="${POSTGRES_DB:-messagehub}"
echo "♻️  正在恢复..."
gunzip -c "$FILE" | docker compose exec -T db psql -U "$DB_USER" -d "$DB_NAME" -q
echo "✅ 恢复完成，建议重启后端并检查：docker compose restart backend && curl -s http://localhost/api/health"
