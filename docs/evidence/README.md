# 初赛「初步验证证据」实测截图索引

> 本目录是官方初赛四件提交材料之一「初步验证」的正式内容。初赛规则明确「重点考察选题的可行性与**初步落地证据**」「若可行性分析或初步验证不成立，作品将无法进入决赛评审」，且「评分以业务闭环为主线，不按孤立功能点累加」。
> 因此本目录只收**能证明系统真实在线跑通**的实测截图，不堆数量、不收无关界面。所有图片均拍摄于线上演示环境，未修改页面内容、未拼接、未合成。

**线上环境**：阿里云 ECS 2 核 4G / Ubuntu 22.04 / 公网 `47.120.71.87`，演示入口 `http://47.120.71.87`，接口文档 `http://47.120.71.87/api/docs`
**拍摄时间**：2026-11-06（部署 11-05，11-06 全量同步复验后补拍）
**拍摄方式**：浏览器无痕窗口（单标签，关闭资讯插件与无关标签页），保留地址栏以证明为线上环境；缩放 100%，窗口 2560×1525 以上，PNG 原图。
**证据数量**：16 张，合计约 17.7 MB；其中 2 张关键图同时嵌入 `docs/POI云图_初赛设计文档.pdf` 第 9 页。

---

## 一、证据链与初赛关注点对照

| 初赛关注点 | 由哪些图证明 | 结论 |
|---|---|---|
| 系统已真实落地、线上可访问 | `01b` `01c` `09` `08.1` | 公网 IP 可打开，健康检查 `status:ok`，接口文档在线 |
| 业务闭环（抓取 → 查询 → 纠错 → 审核 → 回写 → 更新） | `06` `05.1` `05.2` `10` | 运营面板含抓取任务、纠错审核队列、通过/拒绝、已通过回写记录与数据版本留痕 |
| 核心功能质量（组合查询，非孤立功能点） | `02` `03` `04` | 小区详情 → 周边银行距离列表 → 别名搜索，形成完整查询链 |
| 数据真实性与规模 | `05.1` `05.2` `10` `12` | banks 1787 / communities 2115，各区分布求和与合计一致（509 福田区占 28%） |
| 技术可行性与性能实测 | `07` `10` `11` `12` | 热力图、PostGIS 3.7、gzip/ETag 维度隔离、`HTTP 304 / 0 bytes`、截图基线 53 项单测（11-06）；本地 11-08 回归 79 passed + 前端 3 passed |
| 部署可复现、契约完整 | `08.1` `08.2` `09` `10` | 17 个接口操作 + Schemas、三容器状态、健康检查 JSON 原文 |

---

## 二、逐张索引

### A 组 · 地图主界面与交互（证明「跑得起来、点得动」）

| 文件名 | 内容 | 证明什么 |
|---|---|---|
| `01_map_overview.png` | 银行 + 小区双图层全开的全市视图，红/蓝两类水滴，左下比例尺、右下缩放滑块、右上「运行正常」与实时坐标 | 两类 POI 点位渲染正常；对应线上「点小区不出现」缺陷修复后的验收 |
| `01b_default_view.png` | **首屏默认状态**：两个图层均未开启，页面提示「当前未开启任何图层，点击左上角『银行』或『小区』即可显示点位」 | 首屏默认关闭图层的按需加载策略，避免一次性渲染全量点位的性能设计 |
| `01c_zoom_limited.png` | 放大至福田 / 园岭一带（500 m 比例尺），仅开启「小区」图层后的点位分布 | 已开启图层按需全量载入 + 前端 `supercluster` 按视野本地聚类；拖动缩放无网络往返 |
| `02_community_popup.png` | 点击蓝色水滴弹出「园岭新村」信息卡：均价、建成年代、物业费、周边配套、福田区地址、「查看周边银行」按钮 | POI 详情与房产字段补全；字段口径为「测算参考值，非官方成交价」 |
| `03_nearby_banks.png` | 「园岭新村 周边的银行」结果列表：6 家银行，距离 0.21 / 0.21 / 0.28 / 0.32 / 0.55 / 0.56 km | PostGIS `ST_DWithin` + `ST_Distance` 空间关联，是「银行 ↔ 小区」组合查询主证据 |
| `04_search_alias.png` | 搜索框输入「招行」，下拉返回 8 条招商银行网点 | 零配额本地搜索 + 银行简称别名展开；对应「招行返回 0 结果」缺陷的回归验证 |

### B 组 · 数据、可视化与闭环（证明「业务跑得通」）

| 文件名 | 内容 | 证明什么 |
|---|---|---|
| `05.1_stats.png` | 「统计」上半：银行网点密度（合计 1787 家，最高福田区 509 家 / 28%）、小区价格分布（合计 2115 个，5–8 万档 761 个最多） | 数据聚合与可视化；各区数值求和与合计一致 |
| `05.2_stats.png` | 「统计」下半：小区价格分布 0 / 23 / 638 / 761 / 693，查询热点区域 6 次查询（福田区 4 次居首），底部合规声明「均价为按面积基准价与小区特征测算的参考值，非官方成交价，可由用户申报修正」 | 查询日志留痕与热力数据消费；估算值合规标注与用户修正入口 |
| `06_admin_loop.png` | 「运营」：抓取任务、新增 POI 申请、纠错审核队列（AI 审核建议 + 通过/拒绝）、「线上验收网点 纠错 → 0755-88888888 / 已通过」、数据版本记录 | 业务闭环最完整的一张：抓取 → 查询 → 纠错 → 审核回写 → 触发更新；回写值与精简版第 9 页证据表一致 |
| `07_heatmap.png` | 「热力图」开启后的彩色分布，含「小区价格热力 / 低 中 高 / 单位 万/㎡」图例 | 前端 `AMap.HeatMap` 直接消费 `avg_price`，是本轮新增的可视化能力 |

> `06_admin_loop.png` 中「AI 服务不可用，已自动降级」是**设计内的降级策略**（见设计文档第 7 页⑥）：线上已配置 `LLM_API_KEY`（故 `/api/health` 显示 `ai:"llm"`），当大模型调用超时或异常时自动回落到规则引擎，闭环仍可完整运行，属鲁棒性设计而非故障。图注引用本段说明即可，无需替换截图。

### C 组 · 接口契约与线上健康（证明「独立部署可复现」）

| 文件名 | 内容 | 证明什么 |
|---|---|---|
| `08.1_swagger.png` | `/api/docs` 上半：标题「POI云图 · 银行/小区信息采集与查询系统」1.0.0 / OAS 3.1，`poi` 分组抓取、测算、列表、搜索、地图、周边、统计等端点 | 接口契约完整、分组清晰 |
| `08.2_swagger.png` | `/api/docs` 下半：统计与纠错审核端点、`system` 分组 `/health`、Schemas（CorrectionIn / ReviewIn 等） | 纠错闭环与数据模型均有接口定义 |
| `09_health.png` | `/api/health` JSON 原文：`status:ok` / `db:ok` / `ai:llm` / `auth:off` / `version:1.0.0` | 线上健康（`auth:off` 为 11-06 截图基线，当前源码 `auth` 为 token/demo/locked 三态）；与设计文档第 9 页证据表一致 |

> 截图中的 `auth:"off"` 是 **2026-11-06 线上截图基线**（当时写接口匿名开放），截图按历史屏保留、未做任何修改。当前源码 `health` 的 `auth` 为 `token` / `demo` / `locked` 三态：`ALLOW_ANONYMOUS_ADMIN=false` 且配置 `ADMIN_TOKEN` 时写接口 fail-closed，前端令牌存 sessionStorage `poiAdminToken`、仅写请求附 `X-Admin-Token`；抓取队列有界，槽位已满返回 `409`。已在设计文档第 9 页如实披露；正式部署前需配置 `ADMIN_TOKEN` 并收敛 `CORS_ORIGINS`，不作为系统缺陷隐瞒。

### D 组 · 终端实测（证明「命令可复现」）

| 文件名 | 内容 | 证明什么 |
|---|---|---|
| `10_terminal_verify.png` | `docker compose ps`（db / backend `Up (healthy)`，frontend `Up`，端口 `0.0.0.0:80->80`）、`53 passed in 1.51s`（11-06 截图基线）、`PostGIS_Version()` → `3.7 USE_GEOS=1 USE_PROJ=1 USE_STATS=1` | 容器编排、单测、空间索引三项一次跑通 |
| `11_etag.png` | `for L in bank community; do curl ... \| grep -i etag; done` 返回两个不同 ETag | `/poi/map` 缓存键按图层维度隔离（修复「银行缓存串给小区」缺陷） |
| `12_etag_304.png` | 服务器网页终端整屏：A 裸中文 `city=深圳` 返回 400 / 不带 city 返回 200；B `bank → banks 1787 communities 0`、`community → banks 0 communities 2115`；ETag 与 `private, no-cache` 响应头；D `If-None-Match` 重放 → **`HTTP 304 / 0 bytes`**；另含三容器状态、53 passed（11-06 截图基线）、PostGIS 3.7 | 一张覆盖缓存维度隔离、协商缓存生效、数据量、中文参数编码四个结论，是性能与正确性最硬的复现证据 |

---

## 三、复现命令（与截图对应）

```bash
cd ~/message-hub

# 10_terminal_verify
docker compose ps
docker compose exec backend python -m pytest tests/ -q   # 11-06 截图基线: 53 passed；本地 11-08 回归: 79 passed + 前端 3 passed
docker compose exec -T db psql -U postgres -d messagehub -tAc "SELECT PostGIS_Version();"

# 11_etag：两个图层 ETag 不同
for L in bank community; do curl -s -D - -o /dev/null "http://localhost/api/poi/map?layers=$L" | grep -i etag; done

# 12_etag_304：协商缓存真正生效
ET=$(curl -s -D - -o /dev/null "http://localhost/api/poi/map?layers=bank" | grep -i '^etag:' | tr -d '\r' | awk '{print $2}')
echo "ETag=$ET"
curl -s -o /dev/null -w "HTTP %{http_code} / %{size_download} bytes\n" -H "If-None-Match: $ET" "http://localhost/api/poi/map?layers=bank"
# 期望：HTTP 304 / 0 bytes
```

**两个必须注意的口径**

1. URL 里不要写裸中文（如 `city=深圳`）：nginx 1.25 会返回 `400 Invalid HTTP request receive`，需写成百分编码 `%E6%B7%B1%E5%9C%B3`。`12_etag_304.png` 的 A 段就是这条复现记录。
2. `docker-compose.yml` 中只有 **db 与 backend 配置了 healthcheck**，frontend 是 nginx 静态服务、无 healthcheck，因此 `docker compose ps` 中 frontend 只显示 `Up`，不显示 `(healthy)`。各文档中曾出现的「三者均 Up (healthy)」已统一更正，以本目录截图为准。
3. 响应头 `Vary: Accept-Encoding, Origin, Accept-Encoding` 中 `Accept-Encoding` 重复，是 CORS 与 GZip 中间件各追加一次所致，不影响缓存正确性，属已知无害现象。
4. `10` / `12` 两张终端截图里的 `53 passed` 是 **2026-11-06 拍摄时的线上基线**，截图按原屏保留、未做任何修改；2026-11-07 全量体检补测至 **66 passed**（11-07 历史基线），本地 **11-08 回归为 79 passed + 前端 3 passed**（`node:test` 请求门闩行为测试）；线上演示环境仍为截图基线，如需一致可选按 `docs/服务器同步指南.md` §0.5 重建。

---

## 四、已知外部限制（2026-11-07 线上复验）

`GET /api/poi/crawl/tasks` 中有 6 条 scheduled 抓取任务状态为 `failed`，错误信息统一为 `USER_DAILY_QUERY_OVER_LIMIT (infocode=10044)`，即**高德 Web 服务 Key 当日调用配额耗尽**，属外部服务限流而非系统缺陷：已有 1787 家银行 / 2115 个小区数据不受影响，查询、统计、纠错、审核闭环均可正常演示。初赛演示「抓取」环节前请确认配额已重置或更换 Key。**2026-11-07 已补上退避**：`crawler.py` 命中 10044 后立刻中止本轮剩余关键词，冷却到北京时间次日 00:05（配额重置后留 5 分钟余量）；冷却期内的新任务直接快速失败并写明「外部配额耗尽」，不再发起高德请求、不再堆积 failed 任务，版本留痕里带 `quota_exhausted` 标记。

## 五、提交说明

- 本目录作为「初步验证」独立材料提交；`docs/POI云图_初赛设计文档.pdf` 第 9 页嵌入 `01c_zoom_limited.png` 与 `05.2_stats.png` 两张关键图，完整 16 张以本目录为准。
- 图片为浏览器 / 网页终端原屏截图，未做内容修改；为统一观感，部分旧图保留了浏览器标签栏，新补拍的 `01b` / `01c` / `05.2` 采用无痕窗口，均无无关标签与资讯推送。
- 数据量为定时增量后的动态值；`1787` / `2115` 为 2026-11-05 线上实测基线，随抓取任务变化。
