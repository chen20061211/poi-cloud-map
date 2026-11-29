"""高可用编排的静态断言（附加分「高可用 +3」的本地可验证部分）。

为什么要有这个脚本：附加分要求「系统具有高可用设计（负载均衡、容灾）」并且**稳定运行**。
运行证据只能等服务器开出来（11-20 之后），但配置本身可以在本地被机器检查一遍——
否则「设计里有双副本」就只是一句话，写错了也没有任何东西会红。

这里只断言**配置里能证明的事**，不声称已经在跑：
  1. 两个后端副本、各自按自己 8000 端口探活；
  2. 备副本关掉了定时抓取（两个副本同时抓会互相覆盖写库）；
  3. 边缘 nginx 的 upstream 恰好两个副本 + 被动健康检查 + 请求改派；
  4. 后端副本不映射宿主机端口（最小暴露面）；
  5. 演练 / 备份脚本各自包含关键动作，且都处理了 CRLF。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COMPOSE = ROOT / "docker-compose.ha.yml"
NGINX = ROOT / "deploy" / "nginx" / "ha.conf"
DRILL = ROOT / "scripts" / "ha-drill.sh"
BACKUP = ROOT / "scripts" / "pg-backup-restore.sh"

errors: list[str] = []


def check(ok: bool, msg: str) -> None:
    print(("  ok  " if ok else "  FAIL") + "  " + msg)
    if not ok:
        errors.append(msg)


def main() -> int:
    for path in (COMPOSE, NGINX, DRILL, BACKUP):
        check(path.is_file(), f"文件存在：{path.relative_to(ROOT).as_posix()}")
    if errors:
        return 1

    compose = COMPOSE.read_text(encoding="utf-8")
    nginx = NGINX.read_text(encoding="utf-8")
    drill = DRILL.read_text(encoding="utf-8")
    backup = BACKUP.read_text(encoding="utf-8")

    print("[1] 双副本编排")
    check("backend-1:" in compose and "backend-2:" in compose, "两个后端副本都在编排里")
    # 探活必须打自己（127.0.0.1:8000），不能打边缘 nginx：否则一个副本死了，
    # 边缘还在回 200，compose 会一直认为集群健康。
    check(
        compose.count("http://127.0.0.1:8000/api/health") >= 1
        and "healthcheck:" in compose,
        "后端健康检查打的是副本自己的 /api/health",
    )
    check(
        re.search(r"backend-2:\s.*?SCHEDULE_CRAWL_ENABLED:\s*\"false\"", compose, re.S) is not None,
        "备副本显式关闭定时抓取（避免双副本各抓一轮互相覆盖）",
    )
    check(
        "service_healthy" in compose and compose.count("condition: service_healthy") >= 3,
        "frontend 与副本都按 healthy 状态串起启动顺序",
    )
    check(
        "8000:8000" not in compose and "8000}" not in compose,
        "后端副本不映射宿主机端口（最小暴露面）",
    )
    # 端口必须用独立变量 HA_PORT（默认 8080），不能复用线上的 HTTP_PORT：
    # 线上 .env 里 HTTP_PORT=80，${HTTP_PORT:-8080} 会读到 80，HA 就去抢线上端口，
    # `up` 直接 port is already allocated —— 隔离的第 3 层失效。这条断言就是防回退。
    check(
        '"${HA_PORT:-8080}:80"' in compose and "${HTTP_PORT" not in compose,
        "只有边缘 frontend 暴露 HTTP 端口，且用独立 HA_PORT（默认 8080），不复用线上 HTTP_PORT",
    )

    print("[2] 边缘负载均衡")
    upstream = re.search(r"upstream\s+poi_backend\s*\{([^}]*)\}", nginx, re.S)
    check(upstream is not None, "nginx 定义了 upstream poi_backend")
    if upstream:
        servers = re.findall(r"server\s+backend-\d:8000", upstream.group(1))
        body = upstream.group(1)
        check(len(servers) == 2, f"upstream 里恰好两个副本（实际 {len(servers)}）")
        check("max_fails=" in body and "fail_timeout=" in body, "副本配置了被动健康检查参数")
        check("keepalive 16" in body, "upstream 长连接池已开")
    check("proxy_next_upstream" in nginx, "连接失败会自动改派给另一个副本")
    check("proxy_next_upstream_tries 2" in nginx, "改派次数上限显式写成 2")
    check(
        "X-Replica" in nginx,
        "响应头带上实际应答副本（演练靠它证明还有另一个在扛）",
    )

    print("[3] 演练与备份脚本")
    check("X-Replica" in drill, "kill 演练读取 X-Replica 判断副本数")
    check("kill" in drill.lower() or "stop" in drill.lower(), "演练脚本里真的会停掉一个副本")
    check("ROUNDS" in drill, "演练按轮次连续打请求（证明不中断，而不是恢复后补测）")
    check("pg_dump" in backup and "row" in backup.lower(), "备份脚本会导出并逐表比对行数")
    check(
        'grep -q $\'\\r\'' in drill and 'grep -q $\'\\r\'' in backup,
        "两个脚本都自查 CRLF（Windows 检出后在 Linux 上跑会报 $'\\r'）",
    )

    print("[4] 结论")
    if errors:
        print(f"高可用配置断言失败 {len(errors)} 项")
        return 1
    print("高可用配置断言全部通过（静态检查；运行期证据需在服务器上执行 scripts/ha-drill.sh 产生）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
