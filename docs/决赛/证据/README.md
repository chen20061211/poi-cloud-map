# 证据索引（附加分「负载均衡 + 容灾」的原始日志）

日志是脚本在服务器上跑出来的原始输出，未经人工改写。这里说明**每份证明什么、看哪几行、怎么复算**，
评委不必从头读日志。

> 环境：ECS 单机，`docker-compose.ha.yml`（项目名 `poi-ha`，端口 8080）与线上 `docker-compose.yml`
> （项目名 `message-hub`，端口 80）**并行运行**。演练全程线上 80 端口不受影响。
> 仓库路径 `/root/message-hub`，数据卷 `pgdata-ha` 与线上 `pgdata` 隔离。

## 一、双副本 kill 演练 `ha-drill-*.log`

| 文件 | 用途 | 结论 |
|---|---|---|
| `ha-drill-20261129-195717.log` | **主证据**（定稿版） | 三段全过；kill 期间 30 请求 0 失败 / 6 次改派；末尾附 90 行逐请求明细 |
| `ha-drill-20261129-195323.log` | 旁证（同晚前一次） | 三段全过；6 次改派，`X-Replica` 双地址原文两行 |

**怎么读**（以 195717 为准）：

1. `[1/3]` 基线：`172.20.0.3×16` / `172.20.0.4×14` —— 两个副本都在答，改派 0；
2. `[2/3]` kill `backend-2` 同时持续打流量：**非 200 响应 0 个**，其中 **6 次改派**；
   原文 `X-Replica: 172.20.0.4:8000, 172.20.0.3:8000`——逗号前是被 kill 的副本，逗号后是接住的副本；
3. `[3/3]` 拉回后双副本恢复、改派 0；
4. 附录 90 行：每行「状态码 / 应答副本 / 改派次数 / 耗时」，可逐行核对没有 5xx。

**为什么 p95 是 2.0s**：不是卡顿，是 `deploy/nginx/ha.conf` 的 `proxy_connect_timeout 2s` 主动截断——
被 kill 的容器 IP 不再应答 SYN，nginx 等满 2 秒判定 timeout 后 `proxy_next_upstream` 改派，
真正返回只多几毫秒。开源 nginx 没有主动健康检查（Plus 商业功能），第一次探测必然付一次连接超时。
`max_fails=3 / fail_timeout=5s` 之后 5 秒内不会再打到坏副本。

**不要写死容器 IP**：每次 `up` 重建容器，`.3` / `.4` 会互换（两次演练实际就是反的）。

## 二、备份与恢复 `pg-restore-*.log`

| 文件 | 结论 |
|---|---|
| `pg-restore-20261129-203805.log` | dump 480K / 11 表有 TABLE DATA 段；恢复进临时库后 `banks 2404`、`communities 2815`、`query_logs 318` **逐表一致**，postgis 扩展可用，临时库已清理，退出码 0 |

脚本做的是「备份 → 恢复进**新建临时库** → 逐表比对行数 → 删临时库」，全程不写线上库。
为什么必须真恢复一次：只 dump 不 restore，等于把灾难恢复押在一条没跑过的命令上。

## 三、复算命令（任一有 Docker 的机器）

```bash
bash scripts/ha-drill.sh          # 双副本 kill 演练，自带三段判定，日志落到本目录
bash scripts/pg-backup-restore.sh # 备份 + 临时库恢复 + 逐表行数比对
```

前置：`APP_VERSION=ha docker compose -f docker-compose.ha.yml up -d --build --wait`。
判定阈值与卡点处理见 `docs/决赛/部署/双副本与备份恢复.md`。
