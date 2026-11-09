// 搜索候选下拉：固定只展示前 N 条，不做面板内滚动。
//
// 为什么不能加回 `max-height: 260px; overflow-y: auto`：
// 滚动容器会生成一个独立的滚动合成层，Chromium 把它视为「不透明遮挡物」，
// 于是它正下方那一整块高德地图 canvas 被跳过绘制，露出容器底色 #f2f2f2 ——
// 表现为道路与地名全部消失、只剩 DOM 图钉浮着的「地图空了一块」。
// 2026-11-09 在 474×753 / DPR2 视口实测：下拉展开即出现、收起即恢复；
// 去掉滚动层后底图立即恢复，改为 opacity / 半透明背景等合成层 hack 只能缓解。
// 因此这里从结构上限制条数，让下拉永远不需要滚动。
export const SEARCH_DROP_LIMIT = 6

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
