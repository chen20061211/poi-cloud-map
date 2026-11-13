# 用户与任务实测包 · 负责人操作说明

> 用途：给「闭环是否真的跑通」提供**可复算的量化证据**。
> 本目录提供三条互不混用的轨；**不组织真人测试也完全可以交**，走轨 B 即可。
> 目录名沿用初版「真实用户测试」，实际已扩展为「用户 / 任务」两类实测，路径不做改动以免影响已发链接。

## 先说清楚「模拟」这件事

| 做法 | 能不能进答辩 | 说明 |
|---|---|---|
| 把编出来的 15 位「参与者」填进 CSV，写成「请了 15 位同学真实使用」 | ❌ **不能** | 这是伪造证据。评委会追问参与者、原始记录、与 `corrections` 表对账；一旦穿帮，闭环项从加分直接变诚信扣分。 |
| 用脚本**真实调用系统接口**跑 N 轮任务，如实写「N 轮自动化任务实测」 | ✅ 可以 | 每一步的 HTTP 状态、耗时、返回条数都来自真实响应，日志可现场复跑核对。执行者是脚本，不是人，口径说清楚就站得住。 |
| 生成一份带水印的样例一页纸，只用来看版式 | ⚠️ 只能内部演练 | 数字是编的，`--mode demo` 会通篇标红且禁止覆盖正式文件，**不得进任何提交材料**。 |

结论：**不找人可以，把假的当真的不行。** 轨 B 在「可复现性」上甚至比找同学填表更硬——评委能当场重跑。
代价是要如实承认：脚本测不出「界面好不好用、用户满不满意」，这类主观结论本次不做，报告里标 `N/A`。

## 三条轨怎么选

| 轨 | 命令 | 产出 | 能证明什么 | 不能证明什么 |
|---|---|---|---|---|
| **A 真人小样本** | 发 `任务卡.md` → 收两份 CSV → `python make_user_report.py` | `真实使用数据_一页纸.md` | 有人真实用过、主观易用性、真实观察到的错误 | 需要线下拉人；没收到数据就一直是「不得用于答辩」 |
| **B 自动化基准（推荐）** | `run_task_benchmark.py` → `make_user_report.py --mode automated` | `基准运行日志.csv` + `自动化任务基准_一页纸.md` | 端到端链路可用、步骤成功率、P50/P95 耗时、纠错提交与审核链路 | 用户满意度、易用性评分、真实观察纠错 |
| **C 排版演练** | `python make_user_report.py --mode demo` | `样例_一页纸.md` | 什么都不能证明，只看版式 | 一切 |

A 和 B 可以同时做，但要**各自出一页纸、各自标注来源**，数字绝不合并。
B 的一页纸里「参与人数 / 易用性评分」固定是 `N/A`，脚本产生不了主观评价，也不替它编一个。

## 轨 B 三步走（不用找人）

**第 1 步 · 真实跑任务**

```bash
cd docs/决赛/真实用户测试

# 本地最安全；也可以换成部署后的服务器地址
python run_task_benchmark.py --base-url http://localhost:8000 --rounds 20
```

脚本按固定任务流跑 20 轮：`搜索 → 银行列表 → 小区列表 → 银行密度 → 新鲜度 → 闭环指标`，
每步真实发 HTTP 请求，把 `http_status` / `duration_ms` / 返回条数写进 `基准运行日志.csv`。

- 默认**纯只读**，不加任何开关不会写库。
- `freshness` / `closed-loop` 是决赛新增接口，在初赛版本上返回 404 —— 日志**如实记失败**并在一页纸里点名，
  不做补全。**决赛部署后必须重跑一次**，旧日志不能当决赛证据。
- 网络失败记 `http_status=0`；缺令牌的步骤记 `ok=-1`（skipped），绝不补假成功。

本地没起服务也可以直接对**已部署的服务器**跑只读基准（把地址换掉即可），现在就能拿到真实日志：

```bash
python run_task_benchmark.py --base-url http://<已部署地址> --rounds 20
```

初赛版本上 `freshness` / `closed-loop` 两个 404 会被如实记进一页纸并注明「决赛部署后需重跑」，
不用为了凑成功率去改脚本。**决赛部署后请重跑一次**，用新日志覆盖旧结论。

> ⚠️ **副作用（必须知道）**：`search` / `banks` / `communities` 接口本身会写 `query_logs`，
> 20 轮大约增加 60 条查询日志，会影响「查询热点区域」和 freshness 里的 `query_count_7d`。
> 这不是造假（确实是真实查询），但会人为抬高几个区的热度，进而影响 stale 优先调度的排序。
> 因此**优先在本地或批次 3 的纯净 ECS 环境跑**；若必须在现有服务器跑，
> `基准概要.json` 里记了 `started_at` / `finished_at`，答辩前先核对再按需清理：
>
> ```sql
> SELECT query_type, count(*) FROM query_logs
>  WHERE created_at BETWEEN '<started_at>' AND '<finished_at>'
>  GROUP BY query_type;
> -- 确认该时间窗口内没有真实用户查询后再删，别按时间盲删
> DELETE FROM query_logs
>  WHERE created_at BETWEEN '<started_at>' AND '<finished_at>'
>    AND query_type IN ('search', 'list');
> ```

**第 2 步 · 出一页纸**

```bash
python make_user_report.py --mode automated --target-rounds 20
```

生成 `自动化任务基准_一页纸.md`。页首写明「执行者是自动化脚本，不是真人用户」，
并给出答辩可以直接照读的一句话（措辞是「N 轮自动化端到端任务」，不是「N 位用户」）。

**第 3 步（可选）· 把闭环写入侧也跑通**

```bash
# 令牌走环境变量，别写进命令行历史或任何文件
POI_ADMIN_TOKEN='你的令牌' python run_task_benchmark.py \
  --base-url http://localhost:8000 --rounds 20 \
  --with-corrections --with-review
```

- 纠错对象取自系统里**真实存在的** POI，`note` 一律带 `[BENCHMARK]` 并注明「非真人观察到的错误，请拒绝」。
- 审核默认 `approve=false`，只验证队列与回写链路，**不改主表任何一条真实数据**。
  `--approve` 会把假值写进主表，只能在你自己的本地环境用。
- 若确实往服务器写了，答辩前按标记核对 / 清理（进入数据库容器后执行）：

```sql
SELECT count(*) FROM corrections WHERE note LIKE '%[BENCHMARK]%';
-- 确认无误后再删
DELETE FROM corrections WHERE note LIKE '%[BENCHMARK]%';
```

> 运行产物 `基准运行日志.csv`、`基准概要.json`、`样例_一页纸.md` 已在 `.gitignore` 中，
> 只在本地留档：日志含服务地址，样例含编造数字，都不该进公开仓库。答辩时现场出示本地日志即可。

## 轨 A 三步走（如果后来愿意找人）

1. 把 `任务卡.md` 发给同学（哪怕只找 3–5 位，如实写 `N=3`，也是真实的，比编 15 位强得多）。
2. 收 `回收表_纠错.csv` / `回收表_体验.csv`，在「数据运营」页审核后补 `status`、`reviewed_at`、`is_real_observation`。
   服务器导出审核结果：

```bash
BASE=http://<你的地址>
curl -s -H "X-Admin-Token: $POI_ADMIN_TOKEN" "$BASE/api/poi/corrections" \
  | python3 -m json.tool > corrections_snapshot.json
```

> 令牌只放环境变量或服务器 `.env`，**不要写进 CSV、文档、截图或 git**。

3. `python make_user_report.py`（默认 human 模式）。样本不足时一页纸会明确写「不得用于答辩」。

## 口径约定（写进一页纸，避免答辩被追问）

| 名词 | 定义 |
|---|---|
| 任务轮数（轨 B） | 日志中 `run_id` 去重，排除 `PREP` 探测行 |
| 步骤成功率 | `ok=1` /（`ok=1` + `ok=0`）；`ok=-1` 跳过不计入分母 |
| P50 / P95 | 已尝试步骤 `duration_ms` 的最近秩分位数，不插值 |
| 提交数（轨 A） | 回收表里的纠错行数 |
| 真实观察条数 | `is_real_observation=是` 的行数；其余为演示/自测，单独列出不混入 |
| 审核通过率 | `approved / 审核完成数`；采纳率 = `approved / 提交数` |
| 平均处理时长 | 有 `submitted_at` 与 `reviewed_at` 的行，两者之差的均值（分钟） |
| 可用性评分 | **仅轨 A** 的参与者自评 1–5 分均值；轨 B 恒为 N/A |

## 注意事项

1. **不伪造。** human 无数据写「待收集」，automated 无日志写「不得用于答辩」，只有 demo 写编造数字且强制水印、独立文件、禁止覆盖正稿。
2. **不混口径。** 脚本日志不能换算成「用户人数」；真人回收表也不能拿脚本耗时来补空白。
3. **不写个人信息。** 只用编号；纠错内容里如含电话号码，答辩展示时打码。
4. **数字要和系统对得上。** 轨 A 的「提交数」应 ≤ `corrections` 表总数，答辩前用上面的 `curl` 核对；
   轨 B 的日志条数 = `1 + 轮数 × 步骤数`，可现场重跑。
5. **与演示视频配套但别混说。** 视频里走的是一条演示闭环，一页纸证明的是另一批实测，别把两者说成同一批数据。
6. 自测：`python -m unittest -v test_report_modes.py`（8 项，含本地临时 HTTP 服务真跑一遍基准脚本，不碰线上）。
