#!/usr/bin/env bash
# ============================================================
# POI 云图 —— 一键部署脚本
# 赛题四：银行/小区信息采集与查询系统
#
# 用法：
#   ./deploy.sh          # 首次部署 / 更新部署
#   ./deploy.sh --clean  # 清理后重新部署（删除旧容器/镜像）
#
# 前置：已安装 Docker + Docker Compose
# 配置：backend/.env 填入 AMAP_KEY，frontend/.env 填入 VITE_AMAP_KEY
# ============================================================
set -e

cd "$(dirname "$0")"

echo "=============================================="
echo " POI 云图 · 部署脚本"
echo "=============================================="

# ---- 1. 检查 Docker ----
if ! command -v docker >/dev/null 2>&1; then
  echo "❌ 未检测到 Docker，请先安装 Docker"
  exit 1
fi
if ! docker compose version >/dev/null 2>&1; then
  echo "❌ 未检测到 Docker Compose v2，请先安装"
  exit 1
fi
echo "✅ Docker 环境就绪"

# ---- 2. 检查配置文件 ----
if [ ! -f backend/.env ]; then
  echo "⚠️  未找到 backend/.env，从模板创建"
  cp backend/.env.example backend/.env
fi
if [ ! -f frontend/.env ]; then
  echo "⚠️  未找到 frontend/.env，从模板创建"
  cp frontend/.env.example frontend/.env
fi

# 检查高德 Key（前端地图需要，后端抓取需要）
AMAP_KEY=$(grep -E '^AMAP_KEY=' backend/.env | cut -d'=' -f2-)
VITE_KEY=$(grep -E '^VITE_AMAP_KEY=' frontend/.env | cut -d'=' -f2-)
if [ -z "$AMAP_KEY" ]; then
  echo "⚠️  警告：backend/.env 中 AMAP_KEY 为空，后端抓取将无法工作"
fi
if [ -z "$VITE_KEY" ]; then
  echo "⚠️  警告：frontend/.env 中 VITE_AMAP_KEY 为空，前端地图将无法显示"
fi

# ---- 3. 清理（可选）----
if [ "$1" = "--clean" ]; then
  echo "🧹 清理旧容器与镜像..."
  docker compose down --rmi all --remove-orphans 2>/dev/null || true
fi

# ---- 4. 构建并启动 ----
echo "🚀 拉取最新代码..."
git pull 2>/dev/null || echo "  (非 git 环境，跳过 pull)"

echo "🏗️  构建并启动服务..."
docker compose up -d --build

# ---- 5. 等待服务就绪 ----
echo "⏳ 等待服务就绪..."
sleep 5

# ---- 6. 验证 ----
echo ""
echo "=============================================="
echo " 部署完成，验证如下："
echo "=============================================="
docker compose ps

echo ""
echo "📌 访问地址："
echo "   前端界面：http://localhost"
echo "   后端 API 文档：http://localhost:8000/docs（若映射了端口）"
echo ""
echo "💡 首次使用：打开前端「数据运营」页手动触发抓取，或执行："
echo "   curl -X POST \"http://localhost:8000/api/poi/crawl?category=bank\""
echo ""
echo "⚠️  若 AMAP_KEY 为空，请先在 backend/.env 填入高德 Key 后重新执行 ./deploy.sh"
