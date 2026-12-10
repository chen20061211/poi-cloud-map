#!/usr/bin/env bash
# ============================================================
# POI 云图 —— 一键部署脚本
# 赛题四：银行/小区信息采集与查询系统
#
# 【服务器部署推荐用法】带上三个 Key，脚本自动写入各 .env，无需手动编辑：
#   AMAP_KEY=xxx VITE_AMAP_KEY=yyy VITE_AMAP_SECURITY_CODE=zzz ./deploy.sh --clean
#
# 【已手动配好 .env 时】
#   ./deploy.sh           # 首次部署 / 更新部署
#   ./deploy.sh --clean   # 清理旧容器与镜像后重新部署
#
# 前提：Docker + Docker Compose v2；国内服务器需先配置镜像加速器
# 说明：docker compose 的 ${AMAP_KEY} 读【根目录 .env】，不是 backend/.env
#       Vite 在 build 时读【frontend/.env】，两者都必须存在且非空
# ============================================================
set -euo pipefail

cd "$(dirname "$0")"

echo "=============================================="
echo " POI 云图 · 部署脚本"
echo "=============================================="

# 将 KEY=VALUE 写入指定文件（已存在则替换，否则追加）
set_kv() {
  local file="$1" key="$2" val="$3"
  [ -f "$file" ] || : > "$file"
  if grep -qE "^${key}=" "$file"; then
    sed -i "s|^${key}=.*|${key}=${val}|" "$file"
  else
    printf '%s=%s\n' "$key" "$val" >> "$file"
  fi
}

# ---- 1. 检查 Docker ----
if ! command -v docker >/dev/null 2>&1; then
  echo "❌ 未检测到 Docker，请先安装 Docker"; exit 1
fi
if ! docker compose version >/dev/null 2>&1; then
  echo "❌ 未检测到 Docker Compose v2，请先安装"; exit 1
fi
echo "✅ Docker 环境就绪"

# ---- 2. 拉取最新代码（锁定 final 分支）----
# P-F7：线上跑的是 final 分支（见 AGENTS.md），此前 `git pull` 不带分支，
# 在 main 上执行会拉 main 的代码、部署的却是另一套。先断言当前分支就是
# final，否则直接失败（不要静默部署错分支的代码）；再显式拉 origin final。
BRANCH="$(git rev-parse --abbrev-ref HEAD 2>/dev/null || true)"
if [ "$BRANCH" != "final" ]; then
  echo "❌ 当前分支是 '${BRANCH:-未知}'，不是 final：线上部署只认 final 分支" >&2
  echo "   请先执行 git checkout final 再重新部署（main 分支的代码与线上不一致）" >&2
  exit 1
fi
echo "📥 拉取最新代码（origin final，当前分支已确认为 final）..."
# 非交互：未配置凭据时不要让脚本卡在输入账号密码上。
# 但必须醒目提示「正在跑旧代码」——实测服务器曾因静默跳过 pull 一直用旧镜像。
if GIT_TERMINAL_PROMPT=0 git pull origin final 2>/dev/null; then
  echo "  当前版本: $(git rev-parse --short HEAD)（分支 $(git rev-parse --abbrev-ref HEAD)）"
else
  echo "  ⚠️  git pull 失败（多为未配置 Gitee 凭据），将使用当前已拉取的代码"
  echo "     当前版本: $(git rev-parse --short HEAD)"
  echo "     若仓库有更新，请先配置私人令牌或把仓库设为公开后重新执行，避免部署旧代码"
fi

# ---- 3. 初始化配置文件（.env 均被 gitignore，服务器上需生成）----
[ -f .env ]            || cp .env.example .env
[ -f backend/.env ]    || cp backend/.env.example backend/.env
[ -f frontend/.env ]   || cp frontend/.env.example frontend/.env

# 若通过环境变量传入 Key，则写回各配置文件
if [ -n "${AMAP_KEY:-}" ]; then
  set_kv .env         AMAP_KEY "$AMAP_KEY"
  set_kv backend/.env AMAP_KEY "$AMAP_KEY"
  echo "✅ 已写入后端高德 Key（根目录 .env + backend/.env）"
fi
if [ -n "${VITE_AMAP_KEY:-}" ]; then
  set_kv frontend/.env VITE_AMAP_KEY "$VITE_AMAP_KEY"
  echo "✅ 已写入前端地图 Key"
fi
if [ -n "${VITE_AMAP_SECURITY_CODE:-}" ]; then
  set_kv frontend/.env VITE_AMAP_SECURITY_CODE "$VITE_AMAP_SECURITY_CODE"
  echo "✅ 已写入前端安全密钥"
fi
if [ -n "${AMAP_CITY:-}" ]; then
  set_kv .env         AMAP_CITY "$AMAP_CITY"
  set_kv backend/.env AMAP_CITY "$AMAP_CITY"
fi

# 可选增强：匿名开关 / 审核令牌 / CORS / AI 服务 / 端口，仅在显式传入时写入根目录 .env
for K in ALLOW_ANONYMOUS_ADMIN ADMIN_TOKEN SECRET_KEY CORS_ORIGINS \
         LLM_API_KEY LLM_BASE_URL LLM_MODEL LLM_TIMEOUT LLM_MAX_TOKENS LLM_DISABLE_THINKING \
         POSTGRES_USER POSTGRES_PASSWORD POSTGRES_DB HTTP_PORT; do
  eval "V=\${$K:-}"
  if [ -n "$V" ]; then
    set_kv .env "$K" "$V"
    echo "✅ 已写入可选配置 $K"
  fi
done

# 合规爬虫的数值 / 布尔旋钮：显式传入时写回根目录 .env。
# 只处理「无空格、无分号」的标量项；WEB_CRAWL_TARGETS / *_ALLOWED_DOMAINS /
# WEB_CRAWL_USER_AGENT 是自由文本（含分号、括号、空格），不做 sed 回写，
# 需要时直接在 .env 里改，或由 shell 环境透传给 docker compose。
for K in WEB_CRAWL_ENABLED WEB_CRAWL_MIN_INTERVAL_MS WEB_CRAWL_MAX_PAGES \
         WEB_CRAWL_MAX_BYTES WEB_CRAWL_TIMEOUT WEB_CRAWL_ALLOW_LOCAL \
         WEB_CRAWL_ALLOWED_PORTS PRICE_CRAWL_ENABLED PRICE_CRAWL_MIN_INTERVAL_MS \
         PRICE_CRAWL_MAX_PAGES PRICE_SCHEDULE_ENABLED PRICE_SCHEDULE_INTERVAL_HOURS \
         SEED_CRAWL_MODE SCHEDULE_CRAWL_ENABLED TRUST_PROXY_HEADERS; do
  V="${!K:-}"
  if [ -n "$V" ]; then
    set_kv .env "$K" "$V"
    echo "✅ 已写入抓取配置 $K"
  fi
done

# ---- 3.1 评审令牌与写接口默认收紧（fail-closed）----
# 未显式传 ADMIN_TOKEN 且 .env 里也没有时自动生成一个：即使忘记配置，
# 写接口（审核 / 抓取 / 房产重估）也不会匿名裸奔。
# 本地纯演示确实需要匿名写时，显式传 ALLOW_ANONYMOUS_ADMIN=true。
if ! grep -qE '^ADMIN_TOKEN=.+' .env 2>/dev/null; then
  if command -v openssl >/dev/null 2>&1; then
    GEN_TOKEN="$(openssl rand -hex 16)"
  else
    GEN_TOKEN="$(python3 -c 'import secrets; print(secrets.token_hex(16))')"
  fi
  set_kv .env ADMIN_TOKEN "$GEN_TOKEN"
  echo "🔑 已生成评审令牌 ADMIN_TOKEN=$GEN_TOKEN（写入根目录 .env，不入仓库）"
  echo "   演示 / 决赛现场在「数据运营」面板的令牌框填入即可审核与抓取"
fi
# 数据库口令：与 ADMIN_TOKEN 同款「缺失时生成、已有不覆盖」。
# 部署脚本第 3 节开头（for 循环）只会把调用方显式传入的 POSTGRES_PASSWORD
# 写进 .env；未传入且 .env 里也没有时，compose 的 ${POSTGRES_PASSWORD:?}
# 会直接 fail-fast 导致部署失败。这里在它之前生成一个随机口令，保证
# 「零配置部署」也能起来，且口令不会是弱默认值 postgres。
if ! grep -qE '^POSTGRES_PASSWORD=[^[:space:]]+' .env 2>/dev/null; then
  if command -v openssl >/dev/null 2>&1; then
    GEN_PG_PASSWORD=$(openssl rand -hex 32)
  else
    GEN_PG_PASSWORD=$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n')
  fi
  set_kv .env POSTGRES_PASSWORD "$GEN_PG_PASSWORD"
  echo "🔑 已生成数据库口令 POSTGRES_PASSWORD（已写入根目录 .env，不打印、不入仓库）"
fi
# 会话密钥：当前代码未用于加解密，但避免弱默认值 change-me 出现在生产配置里。
# 与 ADMIN_TOKEN 同样只在缺失时生成，已有值不覆盖，保证重启后稳定。
if ! grep -qE '^SECRET_KEY=.+' .env 2>/dev/null; then
  GEN_SECRET="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))' 2>/dev/null || openssl rand -hex 24)"
  set_kv .env SECRET_KEY "$GEN_SECRET"
  echo "🔐 已生成 SECRET_KEY（写入根目录 .env，不入仓库）"
fi
if [ -z "${ALLOW_ANONYMOUS_ADMIN:-}" ]; then
  set_kv .env ALLOW_ANONYMOUS_ADMIN false
  echo "🔒 写接口默认 fail-closed：匿名只能读、只能提交纠错进 pending 队列"
fi

# ---- 4. 校验实际生效的配置（读真正会被使用的文件）----
ROOT_KEY=$(grep -E '^AMAP_KEY=' .env | head -1 | cut -d'=' -f2- || true)
FE_KEY=$(grep -E '^VITE_AMAP_KEY=' frontend/.env | head -1 | cut -d'=' -f2- || true)
FE_SCODE=$(grep -E '^VITE_AMAP_SECURITY_CODE=' frontend/.env | head -1 | cut -d'=' -f2- || true)

WARN=0
if [ -z "$ROOT_KEY" ]; then
  echo "⚠️  根目录 .env 的 AMAP_KEY 为空 → 后端抓取会失败"; WARN=1
fi
if [ -z "$FE_KEY" ]; then
  echo "⚠️  frontend/.env 的 VITE_AMAP_KEY 为空 → 地图无法显示"; WARN=1
fi
if [ -z "$FE_SCODE" ]; then
  echo "⚠️  frontend/.env 的 VITE_AMAP_SECURITY_CODE 为空 → 地图可能报 INVALID_USER_SCODE"; WARN=1
fi
if [ "$WARN" = "1" ]; then
  echo "   补齐办法：AMAP_KEY=xxx VITE_AMAP_KEY=yyy VITE_AMAP_SECURITY_CODE=zzz ./deploy.sh"
else
  echo "✅ 高德 Key 配置齐全"
fi

# ---- 5. 可选清理 ----
if [ "${1:-}" = "--clean" ]; then
  echo "🧹 清理旧容器与镜像..."
  docker compose down --rmi all --remove-orphans 2>/dev/null || true
fi

# ---- 6. 构建并启动（等待容器健康）----
echo "🏗️  构建并启动服务（首次构建需拉取镜像，请耐心等待）..."
if ! docker compose up -d --build --wait --wait-timeout 120; then
  echo "⚠️  当前 Compose 不支持 --wait，降级为普通启动，由脚本自行等待健康" >&2
  docker compose up -d --build
fi

# ---- 7. 验证 ----
echo "⏳ 等待服务就绪..."
echo ""
echo "=============================================="
echo " 部署结果"
echo "=============================================="
docker compose ps

echo ""
echo "🏥 健康检查（/api/health）："
HTTP_PORT=${HTTP_PORT:-$(grep -E '^HTTP_PORT=' .env 2>/dev/null | head -1 | cut -d= -f2 || true)}
HTTP_PORT=${HTTP_PORT:-80}
HEALTH_URL="http://localhost:${HTTP_PORT}/api/health"
HEALTH_OK=0
for i in $(seq 1 12); do
  if curl -sf "$HEALTH_URL" >/dev/null; then
    HEALTH_OK=1
    break
  fi
  echo "   第 ${i} 次探测未通过，5 秒后重试..."
  sleep 5
done
if [ "$HEALTH_OK" = "1" ]; then
  echo "✅ 健康检查通过："
  curl -sf "$HEALTH_URL"
  echo ""
else
  echo "❌ 健康检查失败：${HEALTH_URL} 未返回成功，部署未完成" >&2
  echo "   排查：docker compose ps / docker compose logs backend" >&2
  exit 1
fi

echo ""
echo "📌 访问地址："
echo "   前端界面：http://localhost"
echo "   后端 API 文档：http://localhost/api/docs（经 nginx 反代）"
echo ""
echo "💡 首次抓取（经 nginx 反代，backend 未直接暴露端口）："
echo "   curl -X POST \"http://localhost/api/poi/crawl?category=bank\""
echo "   curl -X POST \"http://localhost/api/poi/crawl?category=community\""
echo ""
echo "💾 定时备份（P2）：本脚本只部署服务，不自动装 cron——"
echo "   服务器上的备份需手动挂一次 crontab（每天 03:00，全量 pg_dump，保留最近 7 份）："
echo "   0 3 * * * cd $(pwd) && ./scripts/backup.sh >> backups/backup.log 2>&1"
echo "   恢复演练：bash scripts/pg-backup-restore.sh（备份→恢复到临时库→逐表比对行数）"
echo ""
if [ "$WARN" = "1" ]; then
  echo "⚠️  Key 未配齐，请先补齐后重新执行本脚本再触发抓取"
fi
