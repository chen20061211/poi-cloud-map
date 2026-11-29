# -*- coding: utf-8 -*-
"""补拍评委指出的「缺数据库实测证据」（初赛评语 T6/W6）——决赛·线上版。

用 psql 真查询运行中的 PostgreSQL/PostGIS，把各业务表行数、多城分布、来源口径、
纠错留痕落地为文本证据。全部是真实 SQL 输出，不编造。

两种目标：
  1. 线上服务器（默认推荐）：SSH 到 ECS 后 `docker compose exec -T db psql ...`
     用法：python docs/决赛/证据截图/capture_db.py --host 47.120.71.87
  2. 本地 Docker：`docker exec poi-yuntu-db-1 psql ...`
     用法：python docs/决赛/证据截图/capture_db.py

环境变量（可选）：
  POI_DIR  服务器项目目录，默认 /root/message-hub
  POI_DB   数据库名，默认 messagehub

产物：docs/决赛/证据截图/数据库实测.txt
"""
from __future__ import annotations

import argparse
import subprocess
import time
from pathlib import Path

OUT = Path(__file__).resolve().parent

# 容器名因 compose 项目名而异：服务器项目目录 message-hub → message-hub-db-1，
# 本地早期 compose 项目 poi-yuntu → poi-yuntu-db-1。自动探测，按实际存在的容器取。
LOCAL_CONTAINER = "message-hub-db-1"
DEFAULT_DIR = "/root/message-hub"
DEFAULT_DB = "messagehub"


def detect_container() -> str:
    """返回实际存在的 db 容器名；都探测不到则回退默认名，让 docker 报错提示。"""
    for name in ("message-hub-db-1", "poi-yuntu-db-1"):
        r = subprocess.run(
            ["docker", "inspect", name],
            capture_output=True, text=True, timeout=15,
        )
        if r.returncode == 0:
            return name
    return LOCAL_CONTAINER


def build_cmd(host: str | None, project_dir: str, db: str) -> list[str]:
    """返回 psql 命令前缀（不含 -c 与 SQL）。host 为 None 时走本地容器。"""
    if host:
        return [
            "ssh", f"root@{host}",
            f"cd {project_dir} && docker compose exec -T db psql -U postgres -d {db}",
        ]
    return ["docker", "exec", LOCAL_CONTAINER, "psql", "-U", "postgres", "-d", db]


def psql(prefix: list[str], sql: str) -> str:
    r = subprocess.run(prefix + ["-c", sql], capture_output=True, text=True, timeout=120)
    return (r.stdout or "") + (r.stderr or "")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default=None, help="线上 ECS 地址（如 47.120.71.87）；省略则用本地容器")
    ap.add_argument("--label", default=None,
                    help="环境行标注（如在服务器上本地跑时写「线上服务器 root@47.120.71.87」）；"
                         "省略则按 host/本地容器自动推断")
    args = ap.parse_args()

    use_remote = bool(args.host)
    container = detect_container() if not use_remote else LOCAL_CONTAINER
    target = (
        args.label if args.label
        else f"线上服务器 root@{args.host}" if use_remote
        else f"本地 Docker 容器 {container}"
    )
    prefix = build_cmd(args.host if use_remote else None, DEFAULT_DIR, DEFAULT_DB)
    if not use_remote:
        prefix = ["docker", "exec", container, "psql", "-U", "postgres", "-d", DEFAULT_DB]

    lines = [
        "数据库实测证据（PostgreSQL/PostGIS 真实 psql 查询输出）",
        "=" * 72,
        "查询时间：" + time.strftime("%Y-%m-%d %H:%M:%S"),
        f"环境：{target}，库 {DEFAULT_DB}",
        "",
        "【1】业务表行数",
        psql(prefix, "SELECT 'banks' AS 表, count(*) AS 行数 FROM banks "
                     "UNION ALL SELECT 'communities', count(*) FROM communities "
                     "UNION ALL SELECT 'crawl_tasks', count(*) FROM crawl_tasks "
                     "UNION ALL SELECT 'corrections', count(*) FROM corrections "
                     "UNION ALL SELECT 'data_versions', count(*) FROM data_versions "
                     "UNION ALL SELECT 'price_quotes', count(*) FROM price_quotes;"),
        "【2】各城市 POI 分布（证明多城市数据真实入库、按 city 隔离）",
        psql(prefix, "SELECT city, count(*) AS 点位数 FROM ("
                     "SELECT city FROM banks WHERE is_active = true UNION ALL "
                     "SELECT city FROM communities WHERE is_active = true) t "
                     "GROUP BY city ORDER BY 点位数 DESC;"),
        "【3】数据来源口径（banks+communities，如实标注，不冒充）",
        psql(prefix, "SELECT 'banks' AS 表, COALESCE(source, '(无来源)') AS source, count(*) AS 行数 "
                     "FROM banks GROUP BY 1,2 "
                     "UNION ALL SELECT 'communities', COALESCE(source, '(无来源)'), count(*) "
                     "FROM communities GROUP BY 1,2 ORDER BY 1, 行数 DESC;"),
        "【4】价格来源口径（source 血缘与 price_origin 已分离，字段串位修复后自证；NULL=OSM 种子无价格，属正常）",
        psql(prefix, "SELECT COALESCE(price_origin, '(null=OSM种子无价格)') AS price_origin, count(*) AS 行数 "
                     "FROM communities GROUP BY 1 ORDER BY 行数 DESC;"),
        "【5】纠错闭环留痕（真实审核状态分布）",
        psql(prefix, "SELECT status, count(*) AS 条数 FROM corrections GROUP BY status ORDER BY 条数 DESC;"),
        "【6】PostGIS 空间扩展在线自证",
        psql(prefix, "SELECT PostGIS_Version();"),
    ]
    text = "\n".join(lines)
    (OUT / "数据库实测.txt").write_text(text, encoding="utf-8")
    print("saved 数据库实测.txt")
    print(text)


if __name__ == "__main__":
    main()
