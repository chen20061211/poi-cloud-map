// 「一句话查」结果的展示层：把后端返回的理解结果翻成人看的标签。
//
// 为什么单独抽成纯函数：这些文案是「AI 到底理解成了什么」的唯一出口，
// 写错一句就等于把模型的误解藏起来。抽出来后可以用 node 直接断言，
// 不必起浏览器；MapView 只负责把它们摆到界面上。
//
// 后端字段（POST /poi/ask）：
//   source   "llm" | "rules"     谁做的解析
//   degraded bool                是否从大模型降级到规则
//   fallback bool                是否连条件都没抓到、改走整句关键词
//   interpreted.chips  []        结构化条件的中文标签
//   interpreted.notes  []        被忽略的条件与原因
//   results.total / result_count 命中总数 / 本次返回条数

const MAX_CHIPS = 8
const MAX_NOTES = 3

/** 后端 AskIn.q 的 max_length=120：超长输入直接发会吃裸 422。 */
export const ASK_MAX_LENGTH = 120

/**
 * 一句话查输入截断（与后端 max_length=120 对齐）：
 * 超长时只发前 120 字并返回 truncated=true，调用方必须在界面上
 * 明确提示用户（MapView 的 ask 释义区），不能静默截断。
 * 用 [...q] 按码点切，避免把 astral 字符的代理对切成两半。
 */
export function truncateAskQuery(q, limit = ASK_MAX_LENGTH) {
  const text = String(q ?? '')
  if ([...text].length <= limit) return { q: text, truncated: false }
  return { q: [...text].slice(0, limit).join(''), truncated: true }
}

/** 结构化的条件标签，最多 8 个（面板宽度有限，多了一行也看不清）。 */
export function askChips(payload) {
  const chips = payload?.interpreted?.chips
  if (!Array.isArray(chips)) return []
  return chips
    .filter((c) => typeof c === 'string' && c.trim())
    .slice(0, MAX_CHIPS)
}

/** 被忽略条件的说明，最多 3 条；全为空时返回空数组（模板不渲染该行）。 */
export function askNotes(payload) {
  const notes = payload?.interpreted?.notes
  if (!Array.isArray(notes)) return []
  return notes
    .filter((n) => typeof n === 'string' && n.trim())
    .slice(0, MAX_NOTES)
}

/**
 * 这次理解是谁做的、有没有掉级。
 * 降级与兜底必须对用户可见：把「规则引擎」说成「大模型」就是虚假宣传。
 */
export function askStatusText(payload) {
  const r = payload || {}
  if (r.fallback) return '未识别出结构化条件，已按整句关键词检索'
  if (r.degraded) return '大模型暂不可用，已用本地规则解析'
  return r.source === 'llm' ? '大模型解析' : '本地规则解析'
}

/** 结果条数与命中总数（总数可能远大于当前展示的条数）。 */
export function askResultHint(payload) {
  const src = payload?.result_source
  const total = Number(payload?.results?.total)
  const shown = Number(payload?.result_count)
  if (src === 'online' && Number.isFinite(total) && total > 0) {
    return `在线实时检索命中 ${total} 条（非本地库）`
  }
  if (src === 'ai_only' && askAiAnswer(payload)) {
    return '本地暂无匹配点位，已由 AI 提供参考回答'
  }
  if (!Number.isFinite(total) || total <= 0) return '没有匹配的数据，换个条件或说法再试'
  const n = Number.isFinite(shown) && shown > 0 ? shown : 0
  return n && n < total ? `共命中 ${total} 条，当前显示 ${n} 条` : `共命中 ${total} 条`
}

/** 非本地 / 开放咨询时由大模型生成的参考回答（空串表示无）。 */
export function askAiAnswer(payload) {
  const s = payload?.ai_answer
  return typeof s === 'string' ? s.trim() : ''
}

/** 外部来源徽标文案（本地库命中时不显示额外徽标）。 */
export function askResultSourceLabel(payload) {
  if (payload?.result_source === 'online') return '高德实时检索'
  if (payload?.result_source === 'ai_only') return 'AI 知识参考'
  return ''
}

/** 解析耗时（毫秒）：一句话查的价值一半在「不用自己拼条件」，另一半在「够快」。 */
export function askLatencyText(payload) {
  const ms = Number(payload?.latency_ms)
  if (!Number.isFinite(ms) || ms < 0) return ''
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)}s` : `${Math.round(ms)}ms`
}
