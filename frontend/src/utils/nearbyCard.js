/**
 * 「周边列表 → 点位信息卡」的纯逻辑（与 DOM / Vue 解耦，便于 node:test 单测）。
 * MapView 负责状态与渲染，这里只处理两件确定性的事：
 *   1. 列表条目 + 图层缓存完整点位的数据合并；
 *   2. 从列表点开的卡片该摆在哪个像素位置。
 */

// 同一时刻只允许一张卡片：用 type:id 标识当前选中的列表项，供高亮与互斥判断
export function nearbyItemKey(kind, item) {
  return `${kind}:${item?.id}`
}

/**
 * 合并优先级：已载入图层的完整点位 > 周边接口条目。
 * 周边接口本身也带弹窗字段（后端 _enrich_nearby 补齐），图层未开时同样能显示完整卡片。
 * 附带「距 X 多少 km」上下文，让从银行服务范围列表点进去的小区卡片有来源说明。
 */
export function buildNearbyCardData(item, full, fromName = '') {
  const base = full || item || {}
  const facilityTypes = base.facility_types
    || [...new Set((base.facilities || []).map((f) => f?.type || f?.category).filter(Boolean))]
  return {
    ...base,
    name: base.name || item?.name || '',
    facility_types: facilityTypes,
    _nearbyFrom: fromName || '',
    _nearbyDistance: item?.distance ?? null,
  }
}

/**
 * 列表点开的卡片优先贴在面板右侧，与列表同一水平线；窄屏放不下时改到面板下方。
 * container / panel 均为 getBoundingClientRect() 的结果（视口坐标），
 * 返回值是相对地图容器左上角的像素 left/top，全部 clamp 在容器内。
 */
export function panelPopupPosition(container, panel, cardWidth = 300, cardHeight = 260) {
  const gap = 12
  const edge = 8
  const clamp = (v, lo, hi) => Math.max(lo, Math.min(v, Math.max(hi, lo)))
  const maxLeft = Math.max(container.width - cardWidth - edge, edge)
  const maxTop = Math.max(container.height - cardHeight - edge, edge)
  const relLeft = panel.left - container.left
  const relTop = panel.top - container.top
  const relRight = panel.right - container.left
  const relBottom = panel.bottom - container.top

  // 右侧空间够 → 与面板并排；不够 → 落到面板下方（窄屏）
  const beside = relRight + gap + cardWidth <= container.width - edge
  const left = beside ? relRight + gap : relLeft
  const top = beside ? relTop : relBottom + gap
  return {
    left: Math.round(clamp(left, edge, maxLeft)),
    top: Math.round(clamp(top, edge, maxTop)),
  }
}

/**
 * 图钉点开的信息卡摆位（F3）：按卡片实测尺寸钳制，而非固定 300×150。
 *
 * 旧实现按 `w-300 / h-150` 钳制，但小区卡实际可达 344px 宽、350–450px 高，
 * 近底边点位的卡片底部按钮会被推出视口且无法滚动到。
 * 调用方传入卡片的 offsetWidth/offsetHeight（未量到时用 CSS 上限 344 与
 * 经验高度 400 兜底）；卡片默认摆在图钉右下方（+16, -24），再整体钳制进容器。
 * 卡片比容器还高时 top 取 8，卡片自身的 max-height + overflow-y:auto 接管滚动。
 */
export function clampPopupPosition(point, container, card = {}) {
  const edge = 8
  const cardWidth = Number.isFinite(card.width) && card.width > 0 ? card.width : 344
  const cardHeight = Number.isFinite(card.height) && card.height > 0 ? card.height : 400
  const w = container?.width || 0
  const h = container?.height || 0
  if (!w || !h) return { left: edge, top: edge }
  const maxLeft = Math.max(w - cardWidth - edge, edge)
  const maxTop = Math.max(h - cardHeight - edge, edge)
  const clamp = (v, lo, hi) => Math.max(lo, Math.min(v, Math.max(hi, lo)))
  return {
    left: Math.round(clamp(point.x + 16, edge, maxLeft)),
    top: Math.round(clamp(point.y - 24, edge, maxTop)),
  }
}
