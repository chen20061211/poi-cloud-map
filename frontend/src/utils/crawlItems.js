// 抓取明细（crawl_items）的展示元数据与纯函数，供 AdminView 与单测共用。
// 动作语义与后端 CrawlItem.action 一一对应，文案不写进模板，避免各界面各说一套。
export const ACTION_META = Object.freeze({
  inserted: { label: '新增', tone: 'ok' },
  updated: { label: '更新', tone: 'ok' },
  skipped: { label: '跳过', tone: 'warn' },
  invalid: { label: '无效', tone: 'bad' },
})

export function actionLabel(action) {
  return (ACTION_META[action] || {}).label || action || '未知'
}

export function actionTone(action) {
  return (ACTION_META[action] || {}).tone || 'warn'
}

// 把 detail.changes（[{field,label,old,new}]）压成一行可读对照，最多 max 条，
// 其余用「等 N 项」收束，避免长表格把界面撑爆。非数组一律返回空串。
export function changeSummary(changes, max = 2) {
  if (!Array.isArray(changes) || !changes.length) return ''
  const parts = changes.slice(0, max).map((c) => {
    const label = c.label || c.field || ''
    const before = c.old === '' || c.old == null ? '空' : String(c.old)
    const after = c.new === '' || c.new == null ? '空' : String(c.new)
    return `${label}: ${before} → ${after}`
  })
  const rest = changes.length - max
  return rest > 0 ? `${parts.join('；')} 等 ${changes.length} 项` : parts.join('；')
}

// 跳过 / 无效原因：detail.reason 优先（后端已写中文原因），没有则按动作给默认说明。
export function itemReason(item) {
  const reason = item && item.detail && item.detail.reason
  if (reason) return String(reason)
  if (item && item.action === 'invalid') return '清洗后判定为脏数据，未入库'
  if (item && item.action === 'skipped') return '被去重 / 人工编辑锁定 / 停用记录保护'
  return ''
}
