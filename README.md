# POI 云图 · 银行 / 小区信息采集与查询系统（赛题四）

> **本仓库为「智能应用创新开发大赛 · 赛题四（银行 / 小区信息采集与查询系统）」的全部参赛代码**——业务表（banks / communities / corrections / data_versions / crawl_tasks / crawl_items / price_quotes / data_edits / query_logs / system_state 共 10 张）与全部业务代码均为赛题四新建。仓库名 `message-hub` 与数据库名 `messagehub` 只是沿用了本账号早期练习仓库的命名，与赛题 A「多平台消息」无关，未复用早期系统任何业务代码。
>
> 自动抓取银行、小区 POI 信息，提供地图式 + 列表式多维度查询，形成
> **「抓取 → 清洗存储 → 查询展示 → 用户反馈 → 审核回写 → 触发更新」** 的完整业务闭环。

| 项目 | 说明 |
|------|------|
| 赛题 | 四 · 银行/小区信息采集与查询系统（抽签锁定） |
| 参赛单位 / 成员 | 25移动互联3-2班 · 陈家兴（学号 `2507040227`） |
| 技术栈 | Vue 3 + Vite + 高德 JS API + supercluster ／ FastAPI + SQLAlchemy ／ PostgreSQL 15 + PostGIS 3 ／ Docker Compose |
| 数据源 | 四源采集：①高德官方 Web 服务 API（amap，合规限频增量去重）②合规网页爬虫（web：robots/Crawl-delay/域名白名单/SSRF 防护/串行限速，抓公开银行·小区·房价页面）③离线镜像（seed）④人工录入（manual）；房价以 `price_quotes` 原始凭证追溯，三层优先级 `user_verified > crawled > estimated`；三个高德 Key 与 `LLM_API_KEY` 自行申请 |
| 源码仓库 | `https://gitee.com/chenjiaxing061211/message-hub`（Gitee `main`，**已公开**，2026-11-08 起可匿名 clone；公开前已完成全历史密钥扫描） |
| 线上演示 | `http://47.120.71.87`；接口文档 `http://47.120.71.87/api/docs` |
| 部署状态 | 阿里云 ECS 2 核 4G / Ubuntu 22.04 / 公网 IP `47.120.71.87`，三容器一键部署，已完成端到端线上验收 |
| 测试 | 后端 `pytest` **710 项全部通过**（含采集配置校验、SSRF 防护、反代限流、房价护栏与凭证指纹、配额冷却作用域、索引自动对齐、连接池参数、名称归一化两档、地图 ETag 指纹、槽位泄漏、请求追踪、保留期清理专项用例）+ `ruff check app tests` 全清；前端 `eslint` 通过、`vite build` 成功、`node --test` **211 项通过**；详见 `docs/改进工作进度.md` §22 |

---

## 一、核心能力

- **数据抓取（四源）**：高德「搜索 POI」API + 合规网页爬虫 + 离线镜像 + 人工录入；定时（6h，热点区域优先）+ 手动 + 反馈触发；`poi_id` 增量去重、限频 0.4s/页、全局串行锁、`10021` 指数退避、失败原因落库；**配额冷却只作用于官方 API 链路**，网页爬虫与离线种子源不消耗配额、不受冷却影响；支持**协作式取消**（已入库保留）、**抓取内容明细**逐条动作/清洗对照、跨源同名去重、人工编辑字段锁定不被覆盖
- **抓取可视化与热更新**：运营页「数据采集控制台」可按数据源 / 类别 / 城市·区县·关键词 / 最大页数 / 页间间隔 / 目标页面逐项配置，手动触发或定时自动抓取；任务详情给出进度、当前步骤、**本次抓取内容（条名逐条）**、**逐页日志与合规检查**，另有**「抓取内容明细」可折叠表格**（页号 / 动作 / 名称 / 页面原始值 → 清洗后值 / 跳过原因与字段级变更，支持动作与页号筛选、分页）；执行中任务在进度行与任务行都有**「停止采集」按钮**（下一页前收尾、已入库不回滚），失败任务可按原配置**一键重跑**；「全局采集配置」把 9 项护栏与两个调度周期落到 `system_state`（`cfg:` 前缀）并**热更新**——改完下一次抓取 / 下一轮调度即生效，不必改 `.env` 或重启容器，但接口**只允许把护栏改得更保守**（白名单只能收窄、间隔只能更慢、页数/体积/超时只能更小），是否允许本地地址、端口白名单与各链路总开关属部署级锁定项，界面只读不可改
- **多维度查询**：地图标注与图层切换、列表筛选排序分页、PostGIS 空间索引组合关联（小区周边银行 / 银行服务范围小区）、区域密度与价格分布统计
- **周边联动**：地图信息卡里的「查看周边小区 / 周边银行」列出按距离升序的结果，**点任意一条名称即弹出该点位的完整信息卡**（均价区间、可信度、物业费、配套、营业时间等），当前项高亮；换点即换卡、同时只保留一张，点地图空白处 / `Esc` / 关闭按钮即收起。周边接口会一次补齐弹窗字段（`_enrich_nearby`），图层未开启时点名称同样能看到完整卡片，并在地图上临时标出点位位置
- **业务闭环**：用户纠错 → AI/规则引擎辅助审核 → 管理员通过 → 按字段白名单回写主表 → `data_versions` 留痕；查询行为写入 `query_logs` 反哺抓取策略
- **合规**：房价以合规网页爬虫抓取公开汇总页（robots/Crawl-delay/域名白名单/SSRF 防护/串行限速），落 `price_quotes` 原始凭证，**运营页每条凭证可展开「原文片段 / 页面指纹」**（白名单 `data-*` 属性原文、64 位整页 SHA-256、来源站点、采集任务号与时间，CSV 同步带这两列），与高德官方 API、人工录入并列「四源」；对无公开基准的城市/区县，高德不返回的房产字段由「公开价格区间 + 特征加权」**合规预估**（`POST /poi/estate/estimate`，幂等、固定种子可复现、写 `data_versions` 留痕；`?force=true` 可按最新板块基准重估存量估算行）：基准为深圳 10 区县 / 50 居住板块的公开价格带（锚点期 **2026-10** 校准、系数 0.8952 / 相对结构期 **2024**，双期公开月报锚点 + 公开报道人工整理，`app/data/shenzhen_plates.py`；**住建部门月报不发布板块级均价**，来源分层、复核状态与「无公开基准不估价」规则见 `docs/房价数据口径与来源登记.md` 与 `app/data/price_baseline.py`），小区按坐标就近匹配板块，估价区间从区县级 ±3.5 万收窄到 ±1 万左右；仅当用户纠错审核通过（`source=user_verified`）后，才把这些真实价格作为 IDW 空间插值基准，估算值绝不回流，`price_low/price_high` 经验波动带与 `confidence` 启发式评分随接口透出并如实标注为**非统计量**；**未登记公开基准的城市 / 区县一律不估价**（`avg_price` 留 NULL），绝不套用深圳价位；价格旁「来源」徽章点开可看双期锚点、8 条来源清单与口径边界（`GET /api/poi/price-baseline`，公开只读、前端零硬编码）
- **零配额搜索**：`/poi/search` 只查本地 PostgreSQL——中文子串 + `pg_trgm` 相似度兜错别字、拼音首字母 / 全拼（zs / zhaos）、坐标距离排序，不消耗高德输入提示配额
- **地图流畅度**：图层按需载入后以内存缓存 + 响应 `ETag` 长期驻留，切图层零网络请求、切回页面 `If-None-Match` 协商（304 保留缓存、200 只重建变化图层），刷新只显示顶部非阻塞小 chip、不再全屏遮罩；拖动与缩放仅查询本地 `supercluster` 索引，Marker 池跨视野复用并差量更新属性；品蓝图钉（银行）/ 青色图钉（小区）纯图标，无数字聚合圈，点击聚合簇弹出该区域点位信息卡（放大改为卡内可选操作）；右下角可拖动缩放滑块 + 左下角比例尺；`AMap.HeatMap` 小区均价热力图（Canvas / 插件失败自动关闭，不影响点位图层）
- **性能三件套**：`GZipMiddleware` 压缩全量点位响应（195KB→27KB，14.2%）、PostGIS `ST_DWithin + GiST`、`/poi/map` 结果内存缓存（map_cache 版本指纹）；`GET /poi/map` 另返回响应内容 + 查询维度 `ETag` + `Cache-Control: private, no-cache` + `Vary: Accept-Encoding`，未变返回 304 但每次仍回源校验，保证抓取 / 审核后地图立即更新；前端视图懒加载 + vendor 分包 + 带哈希资源 immutable 缓存
- **可选 AI**：配置 `LLM_API_KEY` 后由大模型给出纠错审核建议；未配置 / 超时 / 异常一律降级为本地规则引擎，**纯净服务器零依赖可运行**
- **工程化**：管理写接口匿名演示 / 令牌鉴权双模式（`ALLOW_ANONYMOUS_ADMIN` 控制）、参数白名单校验、健康检查、容器自恢复、启动幂等迁移

---

## 二、参赛材料索引

官方《比赛设计文档》要求按阶段提交，本仓库文件与之一一对应：

| 阶段 | 官方要求 | 本仓库文件 |
|------|---------|-----------|
| 初赛 11/20 | 设计文档精简版（≤10 页，含闭环流程图/架构图/接口/表结构） | `docs/初赛设计文档精简版.md` |
| 初赛 11/20 | 可行性分析（技术 / 数据 / 时间 + 难点预案） | `docs/可行性分析.md` |
| 初赛 11/20 | 初步验证（可复现证据） | `docs/项目文档.md` §4.4、§4.4.1 |
| 初赛/决赛 | 源代码 + 提交历史（Gitee） | 本仓库 `git log` |
| 决赛 12/20 | 完整设计文档（≤15 页，含架构图/接口/表结构/精确部署/AI 集成说明） | `docs/项目文档.md` |
| 决赛 12/20 | 独立部署包 | `docker-compose.yml`、`deploy.sh`（联网）、`deploy-offline.sh`（断网镜像包）、`clean.sh`、三个 `.env.example` |
| 决赛 12/20 | 演示视频 5–8 分钟（完整闭环） | `docs/演示脚本.md`（分镜 + 话术 + 命令） |
| 答辩 | 架构 / 部署 / 闭环问答 | `docs/答辩问答手册.md` |
| 备查 | 线上排障实录（不占主文档篇幅） | `docs/运维排障实录.md` |
| 运维 | v1.0.0 后已有服务器同步（git / 令牌 / scp 三方案） | `docs/服务器同步指南.md` |

> 主文档控制在官方 15 页上限内；排障、演示、答辩材料独立成篇，避免「冗余堆叠」扣分。

### 初赛提交材料（按 2026-11-14 版《初赛提交资料要求》重做，当前唯一提交件）

官方 11-14 更新了初赛资料要求（五份 Word + 一份 Excel 清单），据此在 `初赛重做/` 目录重建了一套提交件，**与当前代码逐条对齐**（10 张表 / 51 条路由 · 57 个操作 / 710 项后端回归 / 真实运行截图）：

| # | 官方要求 | 提交件（`初赛重做/`） |
|---|---------|----------------------|
| 1 | 提交清单（Excel） | `00_提交清单.xlsx`（7 行，内容简介与正文一致） |
| 2 | 需求分析（Word） | `01_需求分析.docx`：四类数据来源与合规边界、功能清单 23 项、新增功能 14 项、四张流程图 |
| 3 | 原型设计（Word） | `02_原型设计.docx`：7 行界面清单（含全局采集配置、房价采集控制台）、界面内容与 4 张设计图 |
| 4 | 数据库设计（Word） | `03_数据库设计.docx`：10 张表清单+字段说明+建表 SQL（含 crawl_items / price_quotes / data_edits） |
| 5 | 接口设计（Word） | `04_接口设计.docx`：57 个接口操作的清单与逐条契约，与运行期 OpenAPI 对应 |
| 6 | 初步验证（Word） | `05_初步验证.docx`：技术选型、12 项验证清单、**10 张真实运行截图**（`初赛重做/shots/`） |
| 7 | 其他 | `06_其他.docx`：仓库、部署、线上环境、质量证据、演示视频说明 |

生成与复现：`初赛重做/build_docx.py`（六份 Word）、`gen_xlsx.py`（清单）、`gen_figures.py`（设计图）、`seed_demo.py`（自洽演示库）、`capture_shots.py`（Playwright 截图）。提交前需替换封面队伍名称 / 报名序号、AI 专项对话链接，并在 Word 中对目录域执行一次「更新域」。

> 早期的 `docs/初赛设计文档精简版.*`、`docs/可行性分析.md`、`docs/evidence/` 属上一版要求下的产物，**不再作为本次提交件**，仅作备查与答辩素材。

### 初赛提交定稿（11-20，按此四件交，不分叉）

| # | 官方要求 | 最终提交件 |
|---|---------|-----------|
| 1 | 设计文档精简版 ≤10 页 | `docs/POI云图_初赛设计文档.pdf`（9 页，正式件）/ `.docx`（备用）/ `.md`（源文件） |
| 2 | 可行性分析 | `docs/可行性分析.md` |
| 3 | 初步验证证据 | **`docs/evidence/`：23 张线上实测截图 + 逐张证据索引**（A–D 组全部为线上真实运行画面与服务器终端原屏，正式提交材料）+ 精简版第 9 页证据表及 2 张内嵌截图 + `docs/项目文档.md` §4.4 + `scripts/capture_evidence.py` |
| 4 | 源代码初版 | `https://gitee.com/chenjiaxing061211/message-hub`，Gitee `main` 分支（功能代码 `6b8b2bc`，含完整提交历史） |

**结论**：只交主分支这一套完整系统，**不交**早期 MarkerCluster 版本、完整设计文档（决赛项）、演示视频与部署包（决赛项）、排障/答辩材料（备查）。详细理由与提交前核对清单见 `docs/项目总清单.md` §8。

---

## 三、目录结构

```
├── backend/
│   ├── app/
│   │   ├── main.py               # 入口：建表/幂等迁移/定时调度/健康检查/CORS
│   │   ├── core/                 # config.py 配置、database.py 会话、schema.py 幂等补列
│   │   ├── models/poi.py         # 十张表模型
│   │   ├── services/
│   │   │   ├── crawler.py        # 高德抓取引擎（限频/去重/失败可观测）
│   │   │   ├── poi_service.py    # 查询、PostGIS 空间关联（Haversine 降级兜底）
│   │   │   ├── search_service.py # 本地零配额搜索（中文+拼音+距离）
│   │   │   ├── estate_service.py # 房产字段合规预估 + 版本留痕
│   │   │   ├── feedback_service.py # 纠错审核闭环（字段白名单）
│   │   │   ├── map_cache.py      # /poi/map 全量结果内存缓存（版本指纹失效）
│   │   │   └── ai_service.py     # AI 辅助审核 + 规则引擎降级
│   │   ├── api/poi_routes.py     # POI / 采集控制 / 明细接口（四源抓取 + 取消 + 内容明细）
│   │   ├── api/crawl_config_routes.py # 爬虫治理配置 GET/PUT（公开只读 + 管理端热更新，只可更保守）
│   │   ├── api/price_routes.py    # 真实房价采集 / 凭证溯源 / 覆盖率 / 导出（/poi/prices/*）
│   │   └── api/edit_routes.py     # 人工录入 / 直接编辑 / 字段级审计 / 批量导入 / 停用恢复（/poi/banks、/poi/communities、/poi/edits、/poi/import/*）
│   ├── scripts/fill_community_fields.py # 房产预估脚本入口（与接口共用 service）
│   ├── tests/test_poi.py         # 后端自动化测试（含空间/缓存/简称搜索回归）
│   └── .env.example
├── frontend/
│   ├── src/views/                # MapView（supercluster 聚类）+ 列表/统计/运营悬浮抽屉
│   ├── src/api/poi.js            # 接口封装
│   ├── src/utils/amap.js         # 高德 JS API 加载器（按需插件）
│   ├── vite.config.js            # manualChunks：视图懒加载 + vendor 分包
│   └── nginx.conf                # index.html no-cache / assets immutable
│   └── .env.example
├── docs/                         # 参赛材料（见上表）+ images/ 三张正式图
│   ├── make_diagrams.py          # 可复现图件生成脚本（PNG + SVG）
│   └── make_submission.py        # 由精简版 md 生成正式提交件 docx / pdf
├── db/                           # db 镜像：postgres:15 + 内置 PostGIS 3（Dockerfile + init SQL）
├── scripts/                      # backup.sh / restore.sh（容灾）、capture_evidence.py（证据采集）
├── docker-compose.yml            # 三容器编排 + db/backend 分层 healthcheck（frontend 无）+ 自恢复
├── deploy.sh / deploy-offline.sh / clean.sh  # 一键部署（联网）/ 离线镜像包 / 环境清理
└── .env.example                  # Compose 变量模板
```

---

## 四、快速开始

### 1. 申请密钥

<https://console.amap.com/> → 创建应用 → 添加两个 Key：

| 用途 | 类型 | 变量 |
|------|------|------|
| 后端抓取 | Web 服务 | `AMAP_KEY` |
| 前端地图 | Web 端 (JS API) | `VITE_AMAP_KEY` + `VITE_AMAP_SECURITY_CODE` |

> 密钥一律从控制台复制，不要用截图 OCR（易混淆字符）。三个 `.env` 均被 `.gitignore` 忽略，不入库。

### 2. 一键部署（推荐）

```bash
AMAP_KEY=<后端Key> \
VITE_AMAP_KEY=<前端Key> \
VITE_AMAP_SECURITY_CODE=<安全密钥> \
./deploy.sh
```

脚本会：检查 Docker → 尝试 `git pull` → 生成三处 `.env` → 校验 Key → 构建启动 → 健康检查 → 打印访问地址。
可选增强用环境变量传入即可（不传不影响运行）：`ALLOW_ANONYMOUS_ADMIN`、`ADMIN_TOKEN`、`LLM_API_KEY`、`LLM_BASE_URL`、`CORS_ORIGINS`、`HTTP_PORT`。默认 `ALLOW_ANONYMOUS_ADMIN=false`（写接口 fail-closed）：`deploy.sh` 未收到 `ADMIN_TOKEN` 时自动生成并打印，评委/演示者填入即可；仅本地纯演示可显式传 `ALLOW_ANONYMOUS_ADMIN=true`。

手动等价步骤：

```bash
cp .env.example .env && cp backend/.env.example backend/.env && cp frontend/.env.example frontend/.env
# 填好三个 Key
docker compose up -d --build
```

> **前端构建可复现**：`frontend/package-lock.json` 随仓库提交，构建阶段统一以 `npm ci` 按锁文件安装确定版本依赖后再 `npm run build`；更新依赖须一并更新锁文件，避免不同机器构建产物漂移。
> 国内服务器首次构建请先配置镜像加速，见 `docs/项目文档.md` §5.1.1。
> **db 镜像说明**：db 由 `db/Dockerfile` 从 `postgres:15` 基础镜像本地构建，apt 装 `postgresql-15-postgis-3`（走清华源），**不依赖 Docker Hub 的 `postgis/postgis` 专用镜像**（国内常拉取被拒）。首次构建需下载投影数据包，约数分钟；构建一次后永久缓存。`db/init/01-create-postgis.sql` 在空库首启时建扩展，存量库由后端 `main.py` 的 `_ensure_postgis()` 幂等迁移补齐；若扩展不可用，附近查询自动降级回 Haversine，功能不受影响。

### 3. 首次抓取

```bash
# 经 nginx 反代访问（backend 未对宿主机暴露 8000 端口）
curl -X POST "http://localhost/api/poi/crawl?category=bank&keyword=%E9%93%B6%E8%A1%8C"
# 等该任务 done 后再发第二个（抓取有全局串行锁）
curl -X POST "http://localhost/api/poi/crawl?category=community&keyword=%E5%B0%8F%E5%8C%BA"
# 补齐房产字段（合规预估 + 版本留痕；幂等，可反复执行）
curl -X POST "http://localhost/api/poi/estate/estimate"
```

或直接在前端「数据运营」页点击「手动触发抓取」，页面会轮询任务状态。

### 4. 验证

| 地址 | 说明 |
|------|------|
| `http://localhost/` | 前端（地图 / 列表 / 统计 / 数据运营） |
| `http://localhost/api/docs` | Swagger 接口文档（即核心接口定义） |
| `http://localhost/api/health` | 健康检查（含数据库连通性、AI 模式、版本） |

### 5. 测试

```bash
# 后端（本地 Python 环境或容器内）
cd backend
python -m pytest tests/ -v
# 或：docker compose exec backend python -m pytest tests/ -q

# 前端（Node 内置测试 + 生产构建）
cd frontend
npm test && npm run build
```

后端为 pytest 自动化测试，数量以最终回归结果为准（见 `docs/项目文档.md` §4.1）；前端使用 Node 内置测试运行器（`node:test`），无需额外测试框架，`npm run build` 校验生产构建。

### 5.1 一条线端到端验证（评委可复现）

```bash
bash scripts/verify_all.sh        # 容器 → 单测 → health → 匿名读 → 提交纠错
                                  # → 无令牌审核 401 / 令牌审核回写 → 新值可见
                                  # → 恢复原值 → ETag 304 →（种子模式）频控 429
```

输出写入 `docs/evidence/verify_<时间戳>.log`；脚本结束前会把临时修改的电话恢复原值，不留副作用。

离线演示（配额耗尽日）与清理：

```bash
SEED_CRAWL_MODE=true docker compose up -d      # 抓取改读 backend/db/seed/amap_seed.json（fixture，任务标 source=seed）
docker compose exec backend python scripts/purge_seed.py          # 统计种子行
docker compose exec backend python scripts/purge_seed.py --yes    # 清理（写 data_versions 留痕）
```


### 6. 环境清理

```bash
./clean.sh            # 清理容器/镜像（保留数据卷）
./clean.sh --with-db  # 连数据库卷一并清理（危险，需确认）
```

---

## 五、API 概览（运行期 **51 条路由 / 57 个 OpenAPI 操作**，分 POI / 房价 / 编辑 / 采集控制 / 配置五组；完整定义见 Swagger `/api/docs`）

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/api/poi/crawl` | 触发抓取 |
| GET | `/api/poi/crawl/tasks` | 抓取任务状态与失败原因 |
| GET | `/api/poi/banks` | 银行列表（筛选/排序/分页） |
| GET | `/api/poi/communities` | 小区列表（价格/年代筛选） |
| GET | `/api/poi/search` | 本地零配额搜索（中文/拼音/距离） |
| GET | `/api/poi/map` | 地图点位（图层 `bank,community`；支持 `min_lng/min_lat/max_lng/max_lat` 视野裁剪、`per_district` 按区抽稀；不传则返回全量供前端聚类） |
| GET | `/api/poi/bounds` | 框选矩形范围内 POI |
| GET | `/api/poi/community/{id}/nearby-banks` | 小区周边银行（按距离升序） |
| GET | `/api/poi/bank/{id}/nearby-communities` | 银行服务范围小区 |
| GET | `/api/poi/stats/bank-density` | 各区银行密度 |
| GET | `/api/poi/stats/price-distribution` | 小区均价分布 |
| GET | `/api/poi/price-baseline` | 房价公开来源与校准口径（双期锚点 / 8 条来源 / 口径边界；公开只读，供价格旁「来源」徽章与评委复核） |
| GET | `/api/poi/data-versions` | 数据版本记录（变更留痕） |
| GET | `/api/poi/stats/hot-regions` | 查询热点区域 |
| POST | `/api/poi/estate/estimate` | 房产字段合规预估（幂等，写版本留痕；`?force=true` 按最新板块基准重估存量估算行） |
| POST | `/api/poi/corrections` | 提交纠错（返回 AI 审核建议） |
| GET | `/api/poi/corrections` | 纠错审核队列 |
| POST | `/api/poi/corrections/{id}/review` | 审核并回写主表 |
| GET | `/api/health` | 健康检查 |
| POST | `/api/poi/crawl/tasks/{id}/cancel` | 请求停止采集任务（协作式取消，已入库保留） |
| GET | `/api/poi/crawl/tasks/{id}/items` | 抓取内容明细（逐条动作 / 清洗对照 / 分页筛选） |
| GET | `/api/poi/prices/sources` | 房价数据来源、三层优先级与合规说明 |
| POST | `/api/poi/prices/crawl` | 触发合规房价采集任务 |
| GET | `/api/poi/prices/tasks/{id}` | 房价采集任务详情（进度 / 内容 / 合规日志） |
| GET | `/api/poi/prices/quotes` | 分页查询房价原始采集凭证 |
| GET | `/api/poi/community/{id}/price-trace` | 单小区房价完整溯源 |
| GET | `/api/poi/stats/price-coverage` | 房价三层来源覆盖率 |
| POST | `/api/poi/banks` · `/api/poi/communities` | 人工录入一条银行 / 小区（写 `data_edits`，source=manual） |
| PUT | `/api/poi/banks/{bank_id}` · `/api/poi/communities/{community_id}` | 直接编辑一条记录（乐观锁 + 字段级审计） |
| GET | `/api/poi/edit-fields` | 可编辑字段清单（前端表单与后端白名单同源） |
| POST | `/api/poi/import/{target_type}` | CSV 批量人工录入（逐行校验 / 错误行报告） |
| GET | `/api/poi/import/template` | 下载导入模板（列与可编辑字段同源） |
| GET | `/api/poi/edits` · `/api/poi/edits/{target_type}/{target_id}` | 字段级变更记录（data_edits 审计）与单条记录完整变更历史 |
| POST | `/api/poi/active/{target_type}/{target_id}` | 停用 / 恢复一条记录（软停用，进审计） |
| GET | `/api/poi/export/data-edits.csv` | 导出字段级变更审计 |

> 上表为代表性接口；**完整 51 条路由 / 57 个操作以 Swagger `/api/docs` 为准**。爬虫治理配置热更新已接线：
> `GET /api/poi/crawl/config`（公开只读：生效值 / 部署默认值 / 字段元信息 / 部署级锁定项）与
> `PUT /api/poi/crawl/config`（管理端 + 10 次/60 秒限流；非法项逐条进 `rejected`，整体仍 200），实现见 `backend/app/api/crawl_config_routes.py`。

完整参数、响应模型与错误码见 Swagger；字段级表结构见 `docs/项目文档.md` §2.3。

---

## 六、安全、合规与高可用要点

| 主题 | 实现 |
|------|------|
| 纠错越权 | `EDITABLE_FIELDS` 白名单，禁止改写 `id` / `poi_id` / `version_id` / 内部属性；数值字段二次校验范围 |
| 接口入参 | Pydantic 模型 + `Literal` / `ge` / `le` / `max_length`；排序字段白名单；错误返回标准 4xx |
| 审核鉴权 | 管理写接口默认 fail-closed（`ALLOW_ANONYMOUS_ADMIN=false`）：未携带或不匹配 `X-Admin-Token` 一律拒绝；`deploy.sh` 自动生成令牌并打印，评委填入「数据运营」面板即可审核 / 抓取。仅本地纯演示可显式打开匿名写 |
| 令牌使用 | 前端「数据运营」可输入仅本次会话生效的令牌，随请求头 `X-Admin-Token` 携带；令牌不写入长期存储 |
| 匿名演示边界 | 默认匿名只读 + 只能提交纠错进 `pending`；审核 / 抓取 / 重估必须令牌，避免匿名改主表 |
| 有界抓取队列 | 写接口采用有界抓取队列，已有任务在跑时返回 `409`，避免并发叠加触发高德限流 |
| CORS | 通配来源时自动关闭 `allow_credentials`，避免浏览器拒绝响应 |
| 数据合规 | 四源采集（高德官方 API + 合规网页爬虫 + 离线镜像 + 人工录入），爬虫严格走 robots/Crawl-delay/域名白名单/SSRF 防护/串行限速；房价以 `price_quotes` 原始凭证追溯，三层优先级 `user_verified > crawled > estimated`；无公开基准的城市/区县走可解释合规预估（50 板块公开价格带，2026-10 锚点校准系数 0.8952 / 结构期 2024，仅 `user_verified` 启用 IDW）+ 用户纠错，无公开基准不估价 |
| AI 降级 | 无 Key / 超时 / 异常 → 本地规则引擎，主流程不中断；调用位置见 `docs/项目文档.md` §3.6 |
| 高可用 | 三服务 `restart: unless-stopped`；db / backend / frontend 分层 `healthcheck`、按健康状态依赖启动、数据卷持久化、幂等 schema 迁移 |
| 优雅降级 | PostGIS 不可用→Haversine、pg_trgm 不可用→纯 ILIKE、LLM 不可用→规则引擎，三条降级路径均不影响主流程 |
| 容灾 | `./scripts/backup.sh` 压缩备份并保留最近 7 份；`./scripts/restore.sh` 校验后恢复；定时备份挂 crontab：`0 3 * * * cd /root/message-hub && ./scripts/backup.sh >> backups/backup.log 2>&1`（deploy.sh 部署成功后也会打印这条；恢复演练 `bash scripts/pg-backup-restore.sh`）|
