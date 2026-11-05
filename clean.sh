#!/usr/bin/env bash
# ============================================================
# POI 云图 —— 服务器清理脚本（用于赛题切换后的环境重置）
#
# 用途：彻底清理旧容器、镜像、孤立容器，可选清理旧数据库表
# 用法：
#   ./clean.sh           # 清理容器/镜像（保留数据库数据）
#   ./clean.sh --with-db # 连数据库旧表一并清理（危险，需确认）
# ============================================================
set -e

cd "$(dirname "$0")"

echo "=============================================="
echo " POI 云图 · 清理脚本"
echo "=============================================="

# ---- 1. 停掉并删除容器 + 镜像 + 孤立容器 ----
echo "🧹 停止并删除容器、镜像、孤立容器..."
docker compose down --rmi all --remove-orphans 2>/dev/null || true

# ---- 2. 清理悬空镜像 ----
echo "🧹 清理悬空镜像..."
docker image prune -f 2>/dev/null || true

# ---- 3.（可选）清理旧数据库表 ----
if [ "$1" = "--with-db" ]; then
  echo "⚠️  即将删除旧赛题 A 的数据库表（messages, replies），请确认："
  echo "   输入 yes 继续，其他任意键取消"
  read -r confirm
  if [ "$confirm" = "yes" ]; then
    # 需要先临时启动 db 容器
    docker compose up -d db 2>/dev/null || true
    sleep 3
    docker compose exec -T db psql -U postgres -d messagehub \
      -c "DROP TABLE IF EXISTS messages, replies CASCADE;" 2>/dev/null || true
    echo "✅ 旧表已清理"
  else
    echo "已取消数据库清理"
  fi
fi

# ---- 4. 显示结果 ----
echo ""
echo "=============================================="
echo " 清理完成。当前容器状态："
echo "=============================================="
docker compose ps 2>/dev/null || echo "  (无运行中的容器)"

echo ""
echo "💡 重新部署请执行：./deploy.sh"
