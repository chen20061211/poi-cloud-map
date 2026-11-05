#!/usr/bin/env bash
# POI 云图 · 离线部署包
#
# 用于「指定纯净服务器且无法访问 Docker Hub / Gitee」的场景：
#   bash deploy-offline.sh export   # 联网机器上执行：构建镜像并打包到 offline/
#   bash deploy-offline.sh up       # 目标服务器上执行：加载镜像并启动，全程不联网
#
# 依赖：目标服务器只需 Docker + Compose 插件，无需 Git、无需外网。
set -euo pipefail

APP_VERSION="${APP_VERSION:-1.0.0}"
BUNDLE_DIR="${BUNDLE_DIR:-offline}"
TAR="${BUNDLE_DIR}/poi-yuntu-images-${APP_VERSION}.tar"
IMAGES=(
  "poi-yuntu/backend:${APP_VERSION}"
  "poi-yuntu/frontend:${APP_VERSION}"
  "poi-yuntu/db:${APP_VERSION}"
)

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

    echo "==> 启动（不拉取、不构建）"
    docker compose up -d --no-build
    docker compose ps
    echo "==> 完成，访问 http://<服务器IP>:${HTTP_PORT:-80}/ ，接口文档 /api/docs"
    ;;

  *)
    echo "用法：bash deploy-offline.sh {export|up}" >&2
    exit 1
    ;;
esac
