# 赛题 D「POI 云图」—— AI 分包任务清单（防幻觉版）

> **【历史过程稿 · 非初赛提交材料】** 本文件是 11 月初分工阶段的内部记录，其中的接口数（13+1）、测试数（27）、提交号与仓库状态均为**当时的历史值**，已随开发推进失效。当前唯一口径以 `docs/初赛设计文档精简版.md`、`docs/可行性分析.md`、`docs/项目总清单.md` 与 `docs/evidence/README.md` 为准（18 个路径 / 20 个操作、116 passed + 前端 13 passed、功能代码基线 `6b8b2bc`、Gitee 公开仓库已同步）。保留本文仅供追溯分工过程，请勿据此复核现状。

> **给执行 AI（DeepSeek / Trae）的说明**：
> 本清单的每个任务都写死了「事实约束、文件路径、现有函数名、验收命令、禁止事项」。
> **请只做任务里明确要求的事，不要自行发挥、不要重构无关代码、不要编造数据。**
> 每完成一个任务，必须先跑任务里给的「验收命令」，把结果贴回来，才算完成。

---

## 一、当前项目事实（执行 AI 必读，防止跑偏）

- **项目根目录**：`C:\Users\28559\Desktop\智创比赛`
- **技术栈**：后端 FastAPI + SQLAlchemy + PostgreSQL；前端 Vue3 `<script setup>` + Vite + 高德 JS API。
- **后端服务文件**：`backend/app/services/`（`crawler.py` / `poi_service.py` / `feedback_service.py` / `ai_service.py`）
- **后端路由**：`backend/app/api/poi_routes.py`（13 个业务接口 + 1 个框选接口）
- **数据模型**：`backend/app/models/poi.py`（6 张表：banks / communities / data_versions / crawl_tasks / corrections / query_logs）
- **前端视图**：`frontend/src/views/`（`MapView.vue` / `ListView.vue` / `StatsView.vue` / `AdminView.vue`）
- **前端 API 封装**：`frontend/src/api/poi.js`
- **高德加载工具**：`frontend/src/utils/amap.js`
- **当前测试**：`backend/tests/test_poi.py`，现有 **27 项测试全部通过**（`27 passed in 1.64s`）。
- **运行测试命令**：`cd backend && py -3.11 -m pytest tests/ -q`
- **前端构建命令**：`cd frontend && npm run build`
- **⚠️ 已存在但未提交的改动**：框选功能后端接口 + 前端框选按钮**已经写好**（见下），不要重复实现，只做清单里点名的"收尾"。

---

## 二、任务列表（按优先级排序）

### 【任务 0】先提交/确认框选功能的现状（所有人都要先做）

**背景**：框选功能已经"半完成"，工作区有一批未提交改动。执行任何其它任务前，先确认它没坏。

- 后端 `poi_service.py` 已有 `points_in_bounds()` 函数（第 185 行起），路由 `poi_routes.py` 已有 `GET /bounds` 接口（第 156 行起）。
- 前端 `MapView.vue` 已有「框选查询」按钮、`toggleBoxSelect()`、`queryBox()` 等函数。
- 前端 `api/poi.js` 已有 `fetchPointsInBounds`。

**这一步要做**：跑一次后端测试确认没崩。
```bash
cd backend && py -3.11 -m pytest tests/ -q
```
预期：`27 passed`。如果失败，把错误原文贴回来，不要自己乱改。

---

### 【任务 1】修复「框选高亮」—— 前端（P0，必做）

**现状问题**：`frontend/src/views/MapView.vue` 里的 `highlightBoxed()` 函数是**空实现**（第 421 行，函数体只有注释）。框选后右侧面板列出了结果，但**地图上的 marker 没有任何高亮/隐藏变化**，体验割裂。

**要做的**：实现框选后地图视觉反馈，两种方案二选一（**优先方案 A**）：

- **方案 A（推荐，改动最小）**：框选后，把**框选范围内**的 marker 保持显示、**范围外**的 marker 用 `marker.hide()` 隐藏（高德 Marker 有 `hide()` / `show()` 方法）。关掉框选面板（`closeBox()`）时，把所有 marker `show()` 恢复。
  - 关键点：现在 `markers` 数组存的是 Marker 对象，但**没存 POI 数据**，无法判断哪个 marker 在框内。需要改造 `renderMarkers()`，让它同时保存每个 marker 对应的 `{ lng, lat }`，例如把 `markers.push(marker)` 改成 `markers.push({ marker, lng: b.lng, lat: b.lat })`。
  - 然后在 `highlightBoxed()` 里遍历 `markers`，判断 `lng/lat` 是否落在 `box` 结果的坐标范围内（可以直接遍历 `box.banks` + `box.communities` 的坐标，或直接用 `boxRect` 的 bounds）。
- **方案 B**：框选后清除全部 marker，只为框内 POI 重新 `renderMarkers`。

**验收命令**：
```bash
cd frontend && npm run build
```
预期：构建成功、无报错。再人工确认：浏览器框选一个矩形后，地图上框外的点消失、框内的点保留，关面板后恢复。

**禁止事项**：不要删除或改动 `queryBox()` / `toggleBoxSelect()` 的现有逻辑；不要引入新依赖；不要改后端。

---

### 【任务 2】小区房产字段「预估过渡数据」—— 后端（P0，必做）

**现状问题**：`communities` 表的 `built_year`（建成年代）、`avg_price`（均价）、`property_fee`（物业费）**全部是 NULL**。因为高德 API 不返回这些字段。导致价格筛选、价格分布统计图全是空的。前端却写着"模拟+纠错补充"，是**失实表述**。

**决策（已定）**：先走「预估过渡」方案——用**合理预估数据**填上，前端明确标注"数据为预估，仅供参考，可纠错"，等贝壳官方 API 申请到后再替换真实值。

**要做的**（在 `backend/app/services/` 下新建一个 `estate_service.py`，**不要改 `crawler.py` 的现有逻辑**）：

1. 写一个 `estimate_communities(db, city="深圳")` 函数，对 `avg_price`、`built_year`、`property_fee` 为 NULL 的小区，按**区县（district）**生成合理预估：
   - `avg_price`：按区县给一个基准价 + 小幅随机浮动。深圳各区大致参考（**这是真实市场量级，不是编造**）：南山 8-12万、福田 7-10万、罗湖 5-7万、宝安 5-8万、龙岗 4-6万、龙华 5-7万、盐田 4-6万、光明 4-6万、坪山 3-5万、大鹏 3-5万。单位：元/㎡。
   - `built_year`：2000-2020 之间随机整数（深圳小区年代合理区间）。
   - `property_fee`：2.0-6.0 元/㎡/月，保留 1 位小数。
2. **必须给这些字段加"来源标注"**：把 `source` 字段设为 `estimate`（或新增一个能区分"预估"的标记），并且**写一条 `data_versions` 记录**，`source="estimate"`、`category="community"`、`keyword="房产字段预估过渡数据"`，满足赛题"数据版本管理、记录来源"。
3. 新增一个手动触发接口 `POST /poi/estate/estimate`（在 `poi_routes.py` 里加），调用上面的函数，返回填充了多少条。
4. **随机数必须可复现**：用固定 `random.seed(42)`，保证每次结果一致、可复现（答辩可解释）。

**验收命令**：
```bash
cd backend && py -3.11 -m pytest tests/ -q
```
预期：原有 27 项测试仍通过。再手动验证（有数据库时）：调用接口后 `SELECT count(*) FROM communities WHERE avg_price IS NOT NULL;` 大于 0。

**禁止事项**：**不要**爬任何真实房产网站；**不要**碰 `crawler.py`；**不要**把预估数据写成"真实数据"的表述；前端展示必须带"预估"字样（配合任务 6 一起做）。

---

### 【任务 3】小区列表加「建成年代」筛选 +「区县」下拉 —— 前端（P0，必做）

**现状问题**：
- 后端 `GET /poi/communities` 已经支持 `year_min` / `year_max` 参数（见 `poi_routes.py` 第 120-121 行），但前端 `ListView.vue` 的"小区" tab **只暴露了价格 min/max，没暴露建成年代**。
- 后端支持 `district`（区县）参数，但前端列表**没有区县下拉**，赛题原文要求"按区域筛选"。

**要做的**（改 `frontend/src/views/ListView.vue`，不要改其它文件）：
1. 小区 tab 增加"建成年代"输入（起止两个输入框，对应 `year_min` / `year_max`），传给 `fetchCommunities`。
2. 银行 tab 和小区 tab 都增加"区县"下拉（深圳 11 个区：南山/福田/罗湖/宝安/龙岗/龙华/盐田/光明/坪山/大鹏），对应 `district` 参数。
3. 保持现有样式风格，不改配色布局。

**验收命令**：
```bash
cd frontend && npm run build
```
预期：构建成功。人工确认：小区列表能按年代和区县筛选出结果。

**禁止事项**：不要改后端；不要引入新 UI 库。

---

### 【任务 4】"新增银行/小区"入口 —— 前端（P0，必做）

**现状问题**：赛题原文举的经典闭环例子就是"用户发现某小区周边缺银行，提交**新增银行**请求"。后端 `feedback_service.py` 已经支持 `target_type="new_bank"` / `"new_community"`，但**前端没有这个入口**——用户只能对已有 POI 纠错，无法上报缺失网点。

**要做的**（改 `frontend/src/views/ListView.vue`，或 `MapView.vue`，二选一，**优先做在 ListView**）：
1. 增加一个"上报缺失网点"按钮/入口，弹窗让用户填写：类型（新增银行/新增小区）、名称、大致地址、联系电话（可选）、备注。
2. 提交时调用后端 `submitCorrection`，`target_type` 传 `new_bank` 或 `new_community`，`target_id` 传 `null`，`field` 可传 `"name"`，`poi_name` 传用户填的名称，`note` 传地址/备注。
3. 提交成功后给用户明确反馈（不是 `alert`）。

**验收命令**：
```bash
cd frontend && npm run build
```
预期：构建成功。

**禁止事项**：不要改后端接口签名；`submitCorrection` 的参数结构以 `frontend/src/api/poi.js` 里现有定义为准，**先读那个文件再写**。

---

### 【任务 5】纠错/审核后列表地图自动刷新 —— 前端（P1）

**现状问题**：提交纠错、审核通过后，用户停留在页面看不到数据已更新，要手动刷新。违背赛题"审核后立即反映在地图和列表展示"。

**要做的**：
1. `ListView.vue`：提交纠错成功后，自动重新拉取当前列表。
2. `AdminView.vue`：审核通过后，刷新纠错队列。
3. 如果地图和列表在同一页面，审核后也刷新地图点。

**验收命令**：`cd frontend && npm run build`，构建成功即可。

---

### 【任务 6】前端标注房产字段"预估"来源 —— 前端 + 文档（P1）

**现状问题**：文档和前端对房产字段的表述与事实不符（说是"模拟+纠错"，实际是空/预估）。

**要做的**：
1. `ListView.vue`、`MapView.vue`、`StatsView.vue` 里，凡是展示"均价/建成年代/物业费"的地方，加一个"数据为预估，仅供参考"的角标或说明文字（来源为 `estimate` 时显示）。
2. 同步改 `docs/项目文档.md`、`docs/初赛设计文档精简版.md` 里"价格数据由模拟+纠错补充"的表述，改成"房产字段暂为按区县合理预估 + 用户纠错修正，来源标注为 estimate，待接入官方数据源替换"。

**验收命令**：`cd frontend && npm run build`。

---

### 【任务 7】统计图表视觉增强 —— 前端（P2，可选）

**现状问题**：`StatsView.vue` 的统计图是纯 CSS 条形图，无坐标轴、图例、tooltip，视觉简陋。

**要做的**：在**不引入 echarts / element-plus 等新依赖**的前提下，给条形图加：数值标签、坐标刻度、hover 高亮（纯 CSS/原生 JS 即可）。如果实现成本过高，可只加"数值标签 + hover 高亮"。

**验收命令**：`cd frontend && npm run build`。

---

### 【任务 8】框选接口补真实测试用例 —— 后端（P1）

**现状问题**：`backend/tests/test_poi.py` 里框选接口的测试用例上一轮 mock 方式写错了，其实没真正验证。

**要做的**：重写 `test_points_in_bounds` 相关测试，**正确 mock `db.query()` 的两次调用**（bank 和 community 各一次），用 `side_effect` 返回两个不同的 mock，分别设置 `.filter().all()` 的返回值，验证 `points_in_bounds()` 正确返回范围内的银行和小区的 dict、`count` 计数正确。

**验收命令**：
```bash
cd backend && py -3.11 -m pytest tests/ -q
```
预期：全部通过，且框选测试**确实执行了断言**（不是空跑）。

**禁止事项**：不要为了"让测试通过"而删断言；mock 要真实模拟 `db.query(Bank)` 和 `db.query(Community)` 两次调用。

---

### 【任务 9】服务器同步到最新代码 —— 部署（P1，需你/有服务器权限的人做）

**现状问题（历史记录）**：服务器 HEAD 曾停在旧版 `9267200`，本轮框选、房产预估、AI 建议等新代码没上服务器（当时 Gitee 私有仓库无凭据导致 `git pull` 失败）。该阻塞已于 2026-11-08 仓库公开后消除。

**要做的**：见 `docs/服务器同步指南.md` §0.6（仓库已公开，服务器直接 `git pull origin main` + 重建前后端）：
- 方案 A（已采用）：公开仓库 → `git pull` + `docker compose build backend frontend`
- 方案 B（备用）：Gitee 私人令牌
- 方案 C（备用）：`scp` 直传

**验收命令**：`curl -s http://localhost/api/health`，预期返回 `version=1.0.0, status=ok`。

**禁止事项**：不要手动改服务器上的 `.env` 密钥（避免泄露）；存量库会自动补列，不要手工 ALTER。

---

### 【任务 10】AI 大模型路径跑通一次 —— 后端（P2，可选）

**现状问题**：`ai_service.py` 的规则引擎路径已完整，但大模型（DeepSeek）路径**没在真实环境验证过**（没配 `LLM_API_KEY`）。

**要做的**：如果手头有 DeepSeek API Key，在服务器/本地 `.env` 配 `LLM_API_KEY` + `LLM_BASE_URL` + `LLM_MODEL`，触发一次纠错，确认 `ai_suggestion` 返回来源为 `llm`。没有 Key 就跳过此任务，**不要为了演示编造"已跑通大模型"**。

---

## 三、给执行 AI 的通用禁令（防幻觉红线）

1. **不编造数据**：不要虚构"已接入贝壳""已跑通大模型""覆盖全国"等未发生的事。房产字段当前就是"预估过渡"。
2. **不改无关文件**：每个任务都点明了要改的文件，不要顺手重构其它文件。
3. **不引入新依赖**：前端不装 echarts/element-plus 等；后端不新增第三方库（除非任务明确要求）。
4. **保持中文注释**：新增代码注释用中文，风格与现有代码一致。
5. **验收为准**：每个任务做完必须跑验收命令并贴回结果，不跑验收不算完成。
6. **遇到报错先贴原文**：不要自己猜着改，把报错原文贴回来。

---

## 四、任务依赖关系（谁先谁后）

- **任务 0**（跑测试）→ 所有人第一步，确认现状没坏。
- **任务 1、2、3、4** 相互独立，可并行分给不同的人/AI。
- **任务 6** 依赖任务 2（房产预估做完才能标注"预估"）。
- **任务 8** 依赖任务 1 的 marker 结构改造（如果方案 A 改了 `markers` 数组）。
- **任务 9** 最后做（等代码都改完、提交后再同步服务器）。

---

## 五、我（主控）负责兜底

以上任务给 AI 执行时，如果它产出有疑问、报错卡住、或你想让我核对结果，**把它的输出原样贴给我**，我来判断有没有幻觉、方向对不对。尤其是任务 1（框选高亮）和任务 2（房产预估）这两个核心项，强烈建议做完后让我 review 一遍再提交。
