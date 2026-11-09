#!/usr/bin/env bash
# POI 云图 · 本机一键上传 ECS 并重建（方案 C：scp 直传，不依赖服务器 git 凭据）
#
# 用法（项目根目录）：
#   bash scripts/push-to-server.sh                 # 传文件 + 重建 backend/frontend + 验收
#   NO_REBUILD=1 bash scripts/push-to-server.sh   # 只传文件，不重启容器（线上行为不变）
#   bash scripts/push-to-server.sh 47.120.71.87   # 指定服务器 IP
#
# 前提：本机有 ssh / scp，且能登录 root@<IP>（首次会提示输入密码；
#       配好免密公钥后无需任何输入）。服务器需已存在 /root/message-hub 及 .env。
#
# 安全边界：
#   - 只覆盖代码与配置，不上传本地 .env（服务器沿用自己的密钥）；
#   - 不重建 db 容器、不动 pgdata 数据卷，银行/小区数据不丢；
#   - scp -r 是合并覆盖同名文件，不会删除服务器上的其它文件。
# 注意：这是「方案 C」备用路径，常规同步请用 git pull（docs/服务器同步指南.md §0.7）。
#       当前源码基线为 auth:demo / 110 passed，而 docs/evidence/ 的 16 张 11-06 截图
#       仍是 auth:off / 53 passed 的历史基线，提交初赛材料前须按
#       docs/evidence/README.md 第六节重拍。
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
IP="${1:-47.120.71.87}"
REMOTE="root@${IP}"
DIR="/root/message-hub"

cd "$ROOT"

command -v scp >/dev/null 2>&1 || { echo "缺少 scp，请先安装 OpenSSH 客户端" >&2; exit 1; }
command -v ssh >/dev/null 2>&1 || { echo "缺少 ssh，请先安装 OpenSSH 客户端" >&2; exit 1; }

echo "==> 目标 ${REMOTE}:${DIR}"
echo "==> 1/2 直传改动文件（不传 .env、不动 db 数据卷）"

scp -r backend/app          "${REMOTE}:${DIR}/backend/"
scp -r backend/tests        "${REMOTE}:${DIR}/backend/"
scp -r frontend/src         "${REMOTE}:${DIR}/frontend/"
scp    frontend/package.json frontend/package-lock.json frontend/Dockerfile \
       frontend/vite.config.js frontend/nginx.conf \
       frontend/.env.example "${REMOTE}:${DIR}/frontend/"
scp    backend/.env.example "${REMOTE}:${DIR}/backend/"
scp    .env.example docker-compose.yml deploy.sh deploy-offline.sh "${REMOTE}:${DIR}/"
scp -r scripts              "${REMOTE}:${DIR}/"

echo "==> 上传完成"

if [ "${NO_REBUILD:-0}" = "1" ]; then
  echo "==> NO_REBUILD=1：未重启容器，线上仍运行旧镜像。需要生效时重跑本脚本（不带该变量）。"
  exit 0
fi

echo "==> 2/2 重建 backend/frontend 并验收（db 容器与 pgdata 不动）"
ssh "${REMOTE}" bash -s <<'REMOTE_EOF'
set -euo pipefail
cd /root/message-hub
docker compose build backend frontend
docker compose up -d --force-recreate backend frontend

echo "---- 健康检查 ----"
OK=0
for i in $(seq 1 12); do
  if curl -sf http://localhost/api/health; then echo; OK=1; break; fi
  echo "  第 ${i} 次探测未通过，5 秒后重试..."
  sleep 5
done
if [ "$OK" != "1" ]; then
  echo "健康检查未通过，请查 docker compose logs backend" >&2
  exit 1
fi

echo "---- 容器状态 ----"
docker compose ps

echo "---- 后端回归 ----"
docker compose exec -T backend python -m pytest tests/ -q

echo "---- 图层缓存隔离 ----"
for L in bank community; do
  curl -s "http://localhost/api/poi/map?city=%E6%B7%B1%E5%9C%B3&layers=${L}" \
    | python3 -c 'import sys,json;d=json.load(sys.stdin);print("banks",len(d.get("banks",[])),"communities",len(d.get("communities",[])))'
done
echo "==> 同步完成"
REMOTE_EOF
