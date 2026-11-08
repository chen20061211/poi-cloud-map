#!/usr/bin/env bash
# POI 云图 · 离线部署包
#
# 用于「指定纯净服务器且无法访问 Docker Hub / Gitee」的场景：
#   bash deploy-offline.sh export   # 联网机器上执行：构建镜像并打包到 offline/
#   bash deploy-offline.sh up       # 目标服务器上执行：加载镜像并启动，全程不联网
#
# 依赖：目标服务器只需 Docker + Compose 插件，无需 Git、无需外网。
set -euo pipefail

BUNDLE_DIR="${BUNDLE_DIR:-offline}"

# 版本与镜像名统一从 Compose 的来源解析，避免脚本默认 1.0.0 与根 .env 的 APP_VERSION 不一致。
# 先读根 .env（Compose 同样只读根 .env），再以 docker compose config --images 取真实镜像名。
ENV_APP_VERSION=""
if [ -f .env ]; then
  ENV_APP_VERSION="$(grep -E '^APP_VERSION=' .env | head -n1 | cut -d= -f2- | tr -d '\r' | sed "s/[\"']//g" || true)"
fi
APP_VERSION="${APP_VERSION:-${ENV_APP_VERSION:-1.0.0}}"
TAR="${BUNDLE_DIR}/poi-yuntu-images-${APP_VERSION}.tar"

# 镜像名优先取自 Compose 解析结果（与 docker-compose.yml 的 image 完全一致）；
# 旧版 Compose 不支持 config --images 时，回退到按 APP_VERSION 拼接。
IMAGES=()
while IFS= read -r line; do
  line="$(printf '%s' "$line" | tr -d '\r')"
  case "$line" in
    *poi-yuntu/*) IMAGES+=("$line") ;;
  esac
done < <(docker compose config --images 2>/dev/null || true)
if [ "${#IMAGES[@]}" -eq 0 ]; then
  IMAGES=(
    "poi-yuntu/backend:${APP_VERSION}"
    "poi-yuntu/frontend:${APP_VERSION}"
    "poi-yuntu/db:${APP_VERSION}"
  )
fi

cmd="${1:-}"

case "$cmd" in
  export)
    echo "==> 构建镜像（版本 ${APP_VERSION}）"
    docker compose build
    mkdir -p "$BUNDLE_DIR"
    echo "==> 导出镜像 → ${TAR}"
    docker save -o "$TAR" "${IMAGES[@]}"
    ( cd "$BUNDLE_DIR" && sha256sum "$(basename "$TAR")" > checksum.txt )
    echo "==> 完成，产物大小："
    du -h "$TAR" | awk '{print "    " $1 "\t" $2}'
    echo "    把 offline/ 目录随代码仓库一起拷到目标服务器，再执行："
    echo "    bash deploy-offline.sh up"
    ;;

  up)
    if [ ! -f "$TAR" ]; then
      TAR="$(ls "${BUNDLE_DIR}"/*.tar 2>/dev/null | head -n1 || true)"
    fi
    if [ -z "${TAR:-}" ] || [ ! -f "$TAR" ]; then
      echo "未找到离线镜像包：请确认 ${BUNDLE_DIR}/ 下有 *.tar（先在联网机器执行 export）" >&2
      exit 1
    fi

    if [ -f "${BUNDLE_DIR}/checksum.txt" ]; then
      echo "==> 校验镜像包完整性"
      ( cd "$BUNDLE_DIR" && sha256sum -c checksum.txt )
    fi

    echo "==> 加载镜像：${TAR}"
    docker load -i "$TAR"

    if [ ! -f .env ]; then
      cp -f .env.example .env
      echo "已从 .env.example 生成 .env，请填入 AMAP_KEY 后重新执行。" >&2
      exit 1
    fi
    if ! grep -q '^AMAP_KEY=.\+' .env; then
      echo "警告：.env 中 AMAP_KEY 为空，抓取功能不可用（查询功能不受影响）" >&2
    fi

    echo "==> 启动（不拉取、不构建，等待容器健康，最多 120 秒）"
    if ! docker compose up -d --no-build --wait --wait-timeout 120; then
      echo "警告：当前 Compose 不支持 --wait，降级为普通启动并由脚本检查健康" >&2
      docker compose up -d --no-build
    fi
    docker compose ps

    echo "==> 健康检查（/api/health）"
    HTTP_PORT=""
    if [ -f .env ]; then
      HTTP_PORT="$(grep -E '^HTTP_PORT=' .env | head -n1 | cut -d= -f2- | tr -d '\r' || true)"
    fi
    HTTP_PORT="${HTTP_PORT:-80}"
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
    if [ "$HEALTH_OK" != "1" ]; then
      echo "健康检查未通过：${HEALTH_URL} 未返回成功，离线部署未完成" >&2
      echo "   排查：docker compose ps / docker compose logs backend" >&2
      exit 1
    fi
    echo "==> 健康检查通过，访问 http://<服务器IP>:${HTTP_PORT}/ ，接口文档 /api/docs"
    ;;

  *)
    echo "用法：bash deploy-offline.sh {export|up}" >&2
    exit 1
    ;;
esac
