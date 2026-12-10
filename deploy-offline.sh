#!/usr/bin/env bash
# POI 云图 · 离线部署包
#
# 用于「指定纯净服务器且无法访问 Docker Hub / Gitee」的场景：
#   bash deploy-offline.sh export   # 联网机器上执行：构建镜像并打包到 offline/
#   bash deploy-offline.sh up       # 目标服务器上执行：加载镜像并启动，全程不联网
#
# 依赖：目标服务器只需 Docker + Compose 插件，无需 Git、无需外网。
#
# 【地图 Key 是构建期烤进去的】VITE_AMAP_KEY 由 Vite 在 `docker compose build`
# 时内联进前端静态产物，镜像一旦导出，Key 就定死了；up 时再改 frontend/.env
# 对已导出的镜像无效，地图只会白屏。因此 export 与 up 都会校验
# frontend/.env 里的 VITE_AMAP_KEY：export 时缺 Key 直接失败（不要导出一个
# 白地图的包）；up 时缺 Key 也失败，并提示回联网机器重新 export。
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
    # P-F8：地图 Key 在构建期烤进产物，现在不填，导出的镜像打开就是白地图，
    # 且 up 时再补也来不及（必须重新 export）。缺 Key 直接失败，不导出坏包。
    if ! grep -qE '^VITE_AMAP_KEY=[^[:space:]]+' frontend/.env 2>/dev/null; then
      echo "❌ 未检测到 VITE_AMAP_KEY（frontend/.env 为空或不存在）" >&2
      echo "   地图 Key 在构建期由 Vite 烤进前端镜像，缺 Key 导出的包打开就是白地图，" >&2
      echo "   且 up 时再补 Key 也无效（必须回这里重新 export）。" >&2
      echo "   请先在 frontend/.env 里填入 VITE_AMAP_KEY 再执行 export。" >&2
      exit 1
    fi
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
    # P-F8：up 时再校验一次前端地图 Key。镜像里的 Key 是 export 时烤进去的，
    # up 时改 frontend/.env 对它无效；这里校验的是「随仓库拷过来的
    # frontend/.env」，它是导出时 Key 是否存在的唯一可验证代理——若它缺 Key，
    # 镜像几乎一定也是白地图包，直接失败比部署完才发现白屏好。
    # 修复：回联网机器，在 frontend/.env 里填好 VITE_AMAP_KEY 后重新 export。
    if ! grep -qE '^VITE_AMAP_KEY=[^[:space:]]+' frontend/.env 2>/dev/null; then
      echo "❌ 未检测到 VITE_AMAP_KEY（frontend/.env 为空或不存在），拒绝启动白地图部署" >&2
      echo "   地图 Key 在构建期烤进前端镜像，up 时改配置无法补救。" >&2
      echo "   请回联网机器：在 frontend/.env 里填入 VITE_AMAP_KEY 后重新执行 export，" >&2
      echo "   再把新的 offline/ 拷到本机执行 up。" >&2
      exit 1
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
