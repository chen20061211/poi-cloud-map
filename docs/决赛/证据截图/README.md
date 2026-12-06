# 决赛证据重拍：接口与数据库实测证据（线上服务器版）

初赛成绩：**总分 90 / 等级 A / 总排名第 5（57 队）/ 赛题 D 组第 1**。

评委在评语与审查栏（T6/W6）明确扣分：

> 不足：AI 对话仅本地摘录而非公开链接，**缺接口与数据库实测截图**。
> 图片说明：流程界面齐全清晰，**缺明确接口调用与数据库实测证据**。

本目录补的正是后一类——**接口调用实测** 与 **数据库实测**。

> ⚠️ **本目录是「线上服务器」版证据**。初赛那一版拍的是本地 Docker（`poi-yuntu`），
> 决赛评委看的是线上 `47.120.71.87`，证据必须换成线上实测，否则「本地跑通」≠「线上跑通」。
> 拍摄前先确认：服务器已部署到 `final`（`/api/openapi.json` 应返回 **63 路径 / 69 操作**、
> 含 `/api/poi/cities/price-ref`）。

## 证据清单

| 文件 | 内容 | 对应扣分点 |
|---|---|---|
| `接口实测_01_Swagger接口列表.png` | 线上 `/api/docs` Swagger 接口全列表（**61 接口 / 67 操作**真实渲染） | 接口实证 |
| `接口实测_02_Swagger执行返回200.png` | 线上真实展开 `GET /api/poi/cities` → Try it out → Execute，**Server response 200** + 城市列表 JSON（含 9 城 `price_ref`） | **接口调用实测（核心证据）** |
| `接口实测_03_健康检查JSON.png` | 线上 `/api/health` 原始 JSON（`ai=llm`、`schema_ok=true`） | 接口实证 |
| `数据库实测.txt` | 线上 psql 真查询：6 表行数、10 城分布、`source` 口径、`price_origin` 口径、纠错状态、`PostGIS_Version()` | **数据库实测（核心证据）** |

## 拍摄步骤（部署 `final` 后执行）

前置：服务器已 `git checkout final` 并 `docker compose up -d --build backend frontend`。

```bash
# 1) 接口实测（playwright 依赖在 frontend/node_modules）
cd frontend
node ../docs/决赛/证据截图/capture_swagger.mjs
#   可选：POI_BASE=http://47.120.71.87 POI_TOKEN=<评审令牌> node ...

# 2) 数据库实测
#   方式 A（推荐，本次 11-29 采用）：直接在服务器上跑，用 --label 明确标注线上环境。
#     本地无 SSH 免密时走这条；脚本自动探测 db 容器名（message-hub-db-1）。
#     在服务器 ~/message-hub 下执行：
python3 docs/决赛/证据截图/capture_db.py --label "线上服务器 root@47.120.71.87（ECS·阿里云）"
cat docs/决赛/证据截图/数据库实测.txt   # 贴回本地仓库同名文件并提交
#   方式 B（本地有 SSH 密钥时）：从本地 SSH 到线上执行
python docs/决赛/证据截图/capture_db.py --host 47.120.71.87
```

拍摄完后核对：
- `接口实测_01` 应能看到 **`/api/poi/site-assess`** 与 **`/api/poi/stats/district-supply-demand`**
  三个新接口（这就是 61/67 的直接证据；初赛旧图 57、11-28 线上版 58 均无这三个接口）；
- `接口实测_02` 的 `GET /api/poi/cities` 返回体里带 `price_ref` 字段（城市级参考均价来源）；
- `数据库实测.txt` 环境行显示「线上服务器 root@47.120.71.87」，【3】`source` 覆盖 banks+communities
  两表，且【4】`price_origin` 有分布（证明 `source`/`price_origin` 字段串位已修复）。

## 口径说明（诚实标注，不可编造）

- 表行数、城市分布、`source`/`price_origin` 分布均来自 psql 真查询，随线上数据动态变化，
  **不要手工改数字**，以脚本输出为准。
- `source`（数据血缘：amap / osm / manual / seed）与 `price_origin`（价格来源：estimated /
  crawled / user_verified）是两个字段，本项目已修复「估价改写血缘」缺陷，证据里【3】【4】分列。
- 深圳价格走乐有家成交口径 + 50 板块基准，非深圳 9 城走中指院百城样本均价（L2），
  二者抽样框不同、不可横向比较——截图里若出现 `price_ref` 数值，答辩口径照 `docs/房价数据口径与来源登记.md` 第十二节。

## 仍需补的一类

评委另一个扣分点是 **AI 对话需公开分享链接**（已用 WorkBuddy「分享任务」生成公开链接，
登记在 `docs/决赛/AI对话稿_公开分享版.md`）。评审令牌 `ADMIN_TOKEN` 若用于 Swagger 授权，
不要截图泄露 token 值（截图上打码或注入后再切回）。

## 本轮同时完成的本地闭环（11-28 上午）

- 修复部署缺口：`backend/Dockerfile` 补 `COPY data ./data`，镜像现自带 9 城离线种子（此前 `--import` 在容器内报文件不存在——决赛现场离线部署会踩到）
- 重建镜像后用 `--import` 灌入 9 城 1317 条真实 POI，二次执行全 0（幂等成立）
- `--interval 0.15` 重跑 20 轮基准：161 步、121 成功 / 0 失败，一页纸从「0 轮占位·不得用于答辩」更新为「20 轮·成功率 100%·P95 41ms·可用于答辩」
