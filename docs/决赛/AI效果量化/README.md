# AI 效果量化（批次 2）

> 对应评分项：创新与 AI 应用 5 分（AI 提升闭环体验）、核心功能实现质量 · 边界情况 10 分。
> 结论都在 `AI效果量化_一页纸.md`；这里是可复现的原始件。

| 文件 | 作用 | 状态 |
|---|---|---|
| `AI效果量化_一页纸.md` | 结论页：口径 + 实测表 + 已知边界 + 降级证据 | ✅ 规则列已实测；**大模型列待 Key** |
| `标注集_64条.jsonl` | 64 句中文需求 + 人工标准答案（9 类字段） | ✅ 每行含 `id / tag / query / expect / fallback` |
| `run_ai_eval.py` | 评测脚本：逐条比对，出完全一致率 / 关键条件一致率 / 分项一致率 / 时延 | ✅ 只用标准库 + 后端模块，无第三方依赖 |
| `评测结果_rules.json` | 规则引擎 64 条的逐条命中明细与汇总（可回查每个百分数） | ✅ 真实运行产物 |
| `评测结果_llm.json` | 大模型对照列 | ⏳ 需 `LLM_API_KEY`，**不允许拿规则数字顶替** |

## 怎么跑

```bash
cd docs/决赛/AI效果量化

# 离线、随时可跑（不需要 Key，不需要数据库）
python run_ai_eval.py --engine rules

# 真实调用大模型（64 次请求，按次计费）
python run_ai_eval.py --engine llm --api-key sk-xxx

# 同一套题两边一起跑，直接出对照表
python run_ai_eval.py --engine both --api-key sk-xxx

# 只跑前 10 条冒烟
python run_ai_eval.py --engine llm --api-key sk-xxx --limit 10
```

脚本**不连数据库**：它评的是「解析层」（`ask_service._rules_plan` / `_llm_parse` +
`_normalize` 这套白名单收口），执行层由 `backend/tests/test_ask.py` 用内存 SQLite 覆盖。
这样评测可以在任何机器上复现，也不会往线上 `query_logs` 写测试数据。

## 三条纪律

1. **不混口径**：这是「64 条标注句子的解析一致率」，不是「N 位用户的满意度」。
2. **不编数字**：没有 Key 就不出现大模型列；每个百分数都能在 `评测结果_*.json` 里回查。
3. **错例不删**：`南山区单价六万上下的小区`、`找个环境好一点的小区` 两条已知错例原样留在集合里，
   它们就是「规则引擎的边界在哪」的证据。
