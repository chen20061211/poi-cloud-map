# CI、覆盖率与依赖扫描（批次 3 · 本地部分）

> 对应评分项：**代码规范与安全 5 分**、**架构与独立部署 20 分**（可复现的构建与检查）。
> 实测时间：2026-11-14　|　全部数字来自本机真实运行，命令逐条可复现。

## 一句话结论

**同一组六项检查，本地一条命令跑通（`scripts/ci-local.ps1` → CI GREEN）；
后端 183 项单测全过、覆盖率 73%、29 项 HTTP 冒烟全过、Python 依赖零已知漏洞、
前端 47 项单测 + 构建 + 2 条 Playwright UI 冒烟全过、npm 依赖零漏洞。**

## 六项检查（本地与 CI 一一对应）

| # | 检查 | 命令 | 本次结果 |
|---|---|---|---|
| 1 | 后端单测 + 覆盖率 | `python -m pytest -q --cov=app --cov-report=term-missing --cov-report=xml:coverage.xml` | **183 passed**，总覆盖率 **73%** |
| 2 | HTTP 冒烟（临时 SQLite 起真实应用） | `python scripts/smoke_http.py` | **29 项全通过**（exit 0） |
| 3 | Python 依赖漏洞扫描 | `python -m pip_audit -r requirements.txt --desc` | **No known vulnerabilities found** |
| 4 | 前端单测 | `npm test`（`node --test`） | **47 pass / 0 fail** |
| 5 | 前端生产构建 | `npm run build` | **108 modules，dist 正常** |
| 6 | npm 依赖漏洞扫描 | `npm audit --registry=https://registry.npmjs.org --audit-level=high` | **found 0 vulnerabilities** |
| 7 | 部署制品静态检查 | `docker compose config`（两份编排）+ `bash -n`（两个演练脚本） | **通过**（YAML 锚点确实展开成两个副本；脚本语法无错） |

第 7 项只解析不启动，所以它不证明"容器能起来"，只证明"编排文件和脚本没有语法级错误"——
真正的启动验证在服务器上做（`docs/决赛/部署/` 里的两份手册）。本地留这一步，是因为
编排文件改坏（比如锚点写错、缩进错一格）在服务器上才会炸，本地又没法跑容器，
至少先把语法这层拦住。

另加一条浏览器级冒烟（不属于六项必跑，但批次 3 已落地）：

```bash
cd frontend && npm run test:e2e     # Playwright，2 passed（4.5s～5.8s）
```

## CI 配置放在哪

| 文件 | 作用 |
|---|---|
| `.github/workflows/ci.yml` | 标准 GitHub Actions 语法，push / PR 触发，backend 与 frontend 两个 job，覆盖率 XML 作产物上传 |
| `scripts/ci-local.ps1` | 同一组命令的本地等价脚本，不依赖任何平台，任何 Windows 机器一条命令复现 |

**为什么给两份**：仓库托管在 Gitee，Gitee Go 需要在平台侧开通后按同一组命令配置；
`ci-local.ps1` 是那组命令的唯一权威来源（YAML 只是把它翻译成平台格式）。
这样「CI 能跑通」这件事不取决于平台是否开通——本地随时可复现，答辩现场也能当场跑。

**踩过的坑（写进脚本注释了）**：

- `npm audit` 走国内镜像会返回 `[NOT_IMPLEMENTED] /-/npm/v1/security/*`，
  看起来像漏洞、其实是镜像没实现该接口，所以两处都固定 `--registry=https://registry.npmjs.org`；
- `-ErrorAction SilentlyContinue` 只压错误输出不改退出码，脚本里用 `$LASTEXITCODE` 判断每一步。

## 覆盖率怎么读（73% 不是「盖了 73% 的业务」）

| 模块 | 覆盖率 | 说明 |
|---|---|---|
| `app/api/schemas.py` | 100% | 响应模型 |
| `app/services/ask_service.py` | 87% | 一句话查解析与执行 |
| `app/services/estate_service.py` | 96% | 房产字段预估 |
| `app/services/quality_service.py` | 94% | 数据质量指标 |
| `app/services/search_service.py` | 86% | 搜索与拼音匹配 |
| `app/services/poi_service.py` | 65% | 未覆盖的是 PostGIS 分支与部分统计 SQL（本地 SQLite 跑不到） |
| `app/services/crawler.py` | 55% | 真实抓取链路（要打高德 API），用假响应覆盖了清洗与归一化 |
| `app/main.py` | 0% | 单测刻意不导入 `app.main`（会建表、跑迁移、起调度器），改由 `smoke_http.py` 真起应用覆盖 |

**口径**：73% 是「本机 SQLite + 假 HTTP 服务」下的加权总覆盖率，PostGIS 专属分支与
真实高德抓取不在其中；不把这两个数字混成「全链路 73%」。

## HTTP 冒烟覆盖了什么

29 项断言，七组：

1. 探活（GET / HEAD /api/health、GET /health、`schema_ok` 字段）；
2. 列表查询（条数、字段未丢失、价格过滤、上下限倒置 400）；
3. 搜索与一句话查（命中、distance、方法不对 405、chips 回显、`source=rules`、乱码兜底、只给 lng 400）；
4. 地图 / 框选 / ETag（两类点位、ETag、**弱校验命中 304**、框选条数、边界非法 400）；
5. 六个统计与溯源接口 200，且 `hot-regions` 真的反映出刚才那次 ask 的区县；
6. 鉴权：匿名放行态可读队列，关掉匿名后读队列与触发抓取都 **503**；
7. OpenAPI：六个接口的响应模型都是具名 `$ref`。

## 附带的两个修复

1. **依赖升级**：`vite 5.4 → 7.3.8`、`@vitejs/plugin-vue 5 → 6`。
   起因是 `npm audit` 报了 `esbuild ≤0.24.2`（GHSA-67mh-4wv8-2f99，dev server 可被任意
   网站发请求读响应）。该漏洞只在 dev server 存在、不进产物，但「有告警就修」比「解释
   为什么可以不管」更省事；升级后 47 项单测与构建全过，audit 归零。
2. **OpenAPI 重复 operationId**：`GET /health` 与 `HEAD /health` 曾共用一个
   operationId（FastAPI 的 `api_route(methods=[...])` 只按「函数名_路径」生成），
   Swagger UI 会折叠出两个同锚点条目。已拆成两个路由，并加回归测试守着。

## 还没做的（如实列出）

- **Gitee Go 平台侧未开通**：YAML 已就绪，但从未在 Gitee 上真实触发过一次，
  不能声称「CI 已上线」；
- 真实覆盖率上传到 Codecov 之类没有配置，覆盖率以本地报告与 CI 产物 XML 为准。
