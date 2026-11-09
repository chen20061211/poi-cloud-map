// 搜索候选下拉：与后端 limit 对齐的防御性上限。
//
// 初版（2026-11-09 当天）曾把面板固定为前 6 条并去掉内部滚动，用来规避
// 「滚动合成层被 Chromium 当作不透明遮挡物、其下方高德 canvas 被跳过绘制」
// 导致的地图空白。但这牺牲了 4 条候选，也只治了下拉这一个浮层。
// 最终方案改在 global.css：所有覆盖地图的浮层统一保持极轻微的非不透明，
// 浏览器不再做遮挡剔除，10 条候选与面板滚动都能保留。
// 本模块因此只保留「后端万一返回更多结果时面板不至于无限长」的防御上限。
export const SEARCH_DROP_LIMIT = 10

/** 把搜索结果裁成下拉可见部分，并返回被折叠的条数。 */
export function visibleSearchItems(items, limit = SEARCH_DROP_LIMIT) {
  const rows = Array.isArray(items) ? items : []
  const cap = Number.isFinite(limit) && limit > 0 ? Math.floor(limit) : SEARCH_DROP_LIMIT
  return {
    items: rows.slice(0, cap),
    hiddenCount: Math.max(0, rows.length - cap),
  }
}

/** 被折叠结果的用户提示；没有折叠时返回空串，模板不渲染该行。 */
export function searchDropHint(hiddenCount) {
  return hiddenCount > 0
    ? `还有 ${hiddenCount} 条结果，输入更精确的关键词或到列表页查看`
    : ''
}
