# 安全说明与威胁模型

> 适用版本：`1.0.0`（2026-11）；本文描述的是**实际实现**，不是计划。评委可据此逐条核对代码。

## 一、信任边界：三层分离

公网部署同时要满足「评委能亲手点写操作」与「无严重安全漏洞」，做法是分层而不是全开或全关。

| 层 | 暴露面 | 谁能调用 | 落到哪 |
|---|---|---|---|
| 只读层 | 地图 / 列表 / 搜索 / 附近银行 / 统计 / 房价口径 / `/api/health` / `/api/docs` | 匿名 | 只查，不写 |
| 提交层 | `POST /api/poi/corrections` | 匿名 | **只写入 `pending` 审核队列，永不直接改主表** |
| 管理写层 | 纠错审核、区域重抓、房价重估、种子数据清理 | 必须携带 `ADMIN_TOKEN` | 单事务回写 + `data_versions` 留痕 |

`ALLOW_ANONYMOUS_ADMIN` 默认 `false`（fail-closed）；`ADMIN_TOKEN` 为空时写接口一律拒绝。`deploy.sh` 在未显式传令牌时自动生成随机值并打印给演示者，前端「数据运营」面板提供仅本次会话生效的令牌输入框。

## 二、已实现的控制

| 风险 | 控制 | 位置 |
|---|---|---|
| 令牌被暴力猜测 / 时序侧信道 | `hmac.compare_digest` 常量时间比较；同时支持 `X-Admin-Token` 与标准 `Authorization: Bearer` | `app/api/poi_routes.py: require_admin` |
| 匿名刷抓取烧光高德配额 | 按来源 IP 的滑动窗口频控，3 次/分钟，超出返回 `429` | `poi_routes.py: crawl_rate_limit` |
| 配额冷却重启后失效、继续撞限流 | `10044` 冷却截止时刻持久化到 `system_state` 表，启动时 `restore_quota_block()` 读回；`/api/health` 暴露剩余秒数 | `app/services/crawler.py`、`app/main.py` |
| 纠错接口越权改主键 / 内部字段 | `EDITABLE_FIELDS` 字段白名单，拒绝 `id` / `poi_id` / `version_id` / `_sa_*` / `created_at` | `app/services/feedback_service.py` |
| 排序参数拼进 SQL 造成注入 | `BANK_SORTABLE` / `COMMUNITY_SORTABLE` 白名单，非法值回退主键 | `app/services/poi_service.py` |
| 迁移失败静默导致运行时 500 | 启动迁移异常升为 `logger.warning`，`/api/health` 暴露 `schema_ok` | `app/main.py` |
| 密钥入库 | `.env` / `*.env` 全部被 `.gitignore` 排除，仓库只保留空占位 `.env.example`；`deploy.sh` 生成 `ADMIN_TOKEN` 与 `SECRET_KEY` 写入本地 `.env` | `.gitignore`、`deploy.sh` |
| 重复审核 / 回写中途失败 | `409`（重复审核）、`422`（回写失败保留 `pending`）、单事务回写并留痕 | `feedback_service.review_correction` |
| 外部依赖不可用拖垮主流程 | 三条降级路径：PostGIS→Haversine、`pg_trgm`→ILIKE、LLM→本地规则引擎 | `poi_service.py` / `search_service.py` / `ai_service.py` |

## 三、密钥与数据合规

- 高德 Key、DeepSeek Key、评审令牌均**由参赛方自行申请**，只经环境变量注入容器，不写入源码、不写入镜像层、不写入提交历史。
- 前端 `VITE_*` 变量在构建期内联进静态产物，属于高德 JS API 的公开侧 Key，须在控制台按其规范配置域名白名单；后端 Web 服务 Key 不下发到浏览器。
- 小区均价等房产字段为**公开价格带校准的可解释估算值**（标注 `source` 与来源分层），不是采集值，也不伪装成真实成交价；无公开基准的区县直接不估价。用户申报并经审核通过的真值单独标注，不参与估算。
- 离线种子演示数据（`SEED_CRAWL_MODE=true`）在任务与版本记录里显式标 `source=seed`，公共查询对其隔离；演示后用 `backend/scripts/purge_seed.py --yes` 清理。

## 四、已知边界（如实说明）

1. **没有账号体系与登录态**：管理侧靠单一共享令牌，不是 RBAC。适合单机演示与评委体验，不适合多租户生产。
2. **频控是进程内内存**：单实例有效；启用多副本后各副本各自计数，需换 Redis 之类的共享存储才能保持全局一致。决赛高可用演练会同步标注这一点。
3. **`CORS_ORIGINS` 默认 `*`**：为纯净服务器零依赖启动而设，公网部署应收敛为具体域名（`.env` 一行即可）。
4. **`SECRET_KEY` 当前不参与任何加解密**：系统不使用 JWT / 签名会话，该字段仅为兼容保留；`deploy.sh` 会生成随机值，避免弱默认值出现在生产配置里。
5. **单实例部署**：`restart: unless-stopped` + 分层 healthcheck + `backup.sh` / `restore.sh` 提供基础容灾，尚无负载均衡与自动故障转移。
6. **依赖扫描与 CI**：决赛阶段补 `pip-audit` / `npm audit` 报告与 CI 门禁，当前版本尚未纳入自动化。

## 五、报告安全问题

如发现漏洞，请通过 Gitee 仓库 Issue 或比赛答辩现场直接反馈，并附上复现步骤与影响面。请勿在公开 Issue 中粘贴任何真实 API 密钥。
