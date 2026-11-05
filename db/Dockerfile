# POI 云图 · 数据库镜像（postgres:15 + PostGIS）
#
# 为什么不用 postgis/postgis:15 专用镜像：
#   国内服务器访问 Docker Hub 常被限流/拒绝，postgis 官方镜像拉不下来。
#   这里改用 postgres:15 官方基础镜像 + apt 安装 postgis 扩展，
#   postgres:15 通常已有缓存或更易拉取，且 apt 走国内源更稳。
FROM postgres:15

# 切换到国内 apt 源，加快下载并避免官方源超时（Debian bookworm）
RUN sed -i 's/deb.debian.org/mirrors.tuna.tsinghua.edu.cn/g; s/security.debian.org/mirrors.tuna.tsinghua.edu.cn/g' /etc/apt/sources.list.d/debian.sources 2>/dev/null || \
    sed -i 's/deb.debian.org/mirrors.tuna.tsinghua.edu.cn/g; s/security.debian.org/mirrors.tuna.tsinghua.edu.cn/g' /etc/apt/sources.list 2>/dev/null || true

# 安装 PostGIS 3（postgres:15 基于 Debian bookworm，包名为 postgresql-15-postgis-3）
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        postgresql-15-postgis-3 \
        postgresql-15-postgis-3-scripts \
    && rm -rf /var/lib/apt/lists/*

# 初始化脚本：首次启动数据库时自动创建 postgis 扩展（幂等，仅首次执行）
COPY init/01-create-postgis.sql /docker-entrypoint-initdb.d/
