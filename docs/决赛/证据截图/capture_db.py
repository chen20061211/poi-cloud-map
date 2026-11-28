# -*- coding: utf-8 -*-
"""补拍评委指出的「缺数据库实测证据」（初赛评语 W6）。

用 psql 真查询运行中的 PG 库（容器 poi-yuntu-db-1），把各业务表行数、9 城分布、
数据来源口径落地为文本证据。全部是真实 SQL 输出，不编造。
用法：python docs/决赛/证据截图/capture_db.py
产物：docs/决赛/证据截图/数据库实测.txt
"""
from __future__ import annotations

import subprocess
import time
from pathlib import Path

OUT = Path(__file__).resolve().parent


def psql(sql: str) -> str:
    r = subprocess.run(
        ["docker", "exec", "poi-yuntu-db-1", "psql", "-U", "postgres",
         "-d", "messagehub", "-c", sql],
        capture_output=True, text=True, timeout=60,
    )
    return (r.stdout or "") + (r.stderr or "")


def main() -> None:
    lines = [
        "数据库实测证据（本地 Docker PostgreSQL/PostGIS，真实 psql 查询输出）",
        "=" * 72,
        "查询时间：" + time.strftime("%Y-%m-%d %H:%M:%S"),
        "环境：docker compose -p poi-yuntu，容器 poi-yuntu-db-1，库 messagehub",
        "",
        "【1】业务表行数",
        psql(
            "SELECT 'banks' AS 表, count(*) AS 行数 FROM banks "
            "UNION ALL SELECT 'communities', count(*) FROM communities "
            "UNION ALL SELECT 'crawl_tasks', count(*) FROM crawl_tasks "
            "UNION ALL SELECT 'corrections', count(*) FROM corrections "
            "UNION ALL SELECT 'data_versions', count(*) FROM data_versions "
            "UNION ALL SELECT 'price_quotes', count(*) FROM price_quotes;"
        ),
        "【2】各城市 POI 分布（证明多城市数据真实入库、按 city 隔离）",
        psql(
            "SELECT city, count(*) AS 点位数 FROM ("
            "SELECT city FROM banks WHERE is_active = true UNION ALL "
            "SELECT city FROM communities WHERE is_active = true) t "
            "GROUP BY city ORDER BY 点位数 DESC;"
        ),
        "【3】数据来源口径（如实标注，不冒充）",
        psql("SELECT source, count(*) AS 行数 FROM banks GROUP BY source ORDER BY 行数 DESC;"),
        "【4】纠错闭环留痕（真实审核状态分布）",
        psql("SELECT status, count(*) AS 条数 FROM corrections GROUP BY status ORDER BY 条数 DESC;"),
    ]
    text = "\n".join(lines)
    (OUT / "数据库实测.txt").write_text(text, encoding="utf-8")
    print("saved 数据库实测.txt")
    print(text)


if __name__ == "__main__":
    main()
