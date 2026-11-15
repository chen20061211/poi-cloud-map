/**
 * 地图点位 ↔ 周边列表「双向联动」的纯逻辑（与 DOM / 高德实例解耦，便于 node:test 单测）。
 *
 * 联动有两个方向，这里的函数只回答「该命中哪一行」「要不要滚、滚到哪」，
 * 真正的图钉放大、列表滚动、展开折叠都留在 useMapView.js / 模板里做。
 *   1. 列表悬停 / 键盘聚焦 → 找到同 id 的图钉；
 *   2. 点击图钉 → 在周边列表里找到对应行并滚到可见区。
 */
import { nearbyItemKey } from '../../utils/nearbyCard.js'

/**
 * 按 id 在列表里找行号；找不到 / 空列表 / 非法 id 一律 -1。
 * 后端 id 是数字，而模板里的 dataset、URL 参数可能是字符串，
 * 因此统一转字符串比较，避免「同一条点位因为 7 !== '7' 而联动失效」。
 */
export function findItemIndex(items, id) {
  if (!Array.isArray(items) || !items.length) return -1
  if (id == null || id === '') return -1
  const target = String(id)
  return items.findIndex((it) => it && it.id != null && String(it.id) === target)
}

/**
 * 图钉点击 → 列表行的解析结果。
 * 周边列表的条目类型固定是「周边结果的类型」（银行列表里全是小区，反之亦然），
 * 只有与图钉类型一致时才可能命中；类型不一致直接返回未命中，
 * 不拿另一个图层的同 id 点位去凑高亮。
 */
export function resolveListLink(listKind, kind, items, id) {
  if (!listKind || !kind || listKind !== kind) return { index: -1, key: '' }
  const index = findItemIndex(items, id)
  if (index < 0) return { index: -1, key: '' }
  return { index, key: nearbyItemKey(kind, items[index]) }
}

/**
 * 计算把某一行滚进可见区所需的 scrollTop；已完整可见返回 null（调用方就不写滚动，避免抖动）。
 *
 * @param {object} o
 * @param {number} o.rowTop     行顶部相对滚动内容顶部的偏移（content 坐标）
 * @param {number} o.rowHeight  行高
 * @param {number} o.viewHeight  可视区高度（clientHeight）
 * @param {number} o.scrollTop  当前滚动位置
 * @param {number} [o.padding]  滚动后行与上下边缘留白
 * @param {number} [o.maxScroll] 最大可滚动距离，用于 clamp，缺省不设上限
 *
 * 首行 / 末行的边界特意不写滚动：首行在顶部、末行在底部时本来就看得到，
 * 再 scrollTo 一个相同的值会让「点击图钉」产生一次无意义的滚动动画。
 */
export function computeRowScroll({ rowTop, rowHeight, viewHeight, scrollTop, padding = 8, maxScroll }) {
  if (![rowTop, rowHeight, viewHeight, scrollTop].every(Number.isFinite)) return null
  if (viewHeight <= 0 || rowHeight <= 0) return null
  let target = null
  if (rowTop < scrollTop) {
    target = rowTop - padding // 行在视口上方：向上滚
  } else if (rowTop + rowHeight > scrollTop + viewHeight) {
    target = rowTop + rowHeight + padding - viewHeight // 行在视口下方：向下滚
  }
  if (target == null) return null
  const upper = Number.isFinite(maxScroll) ? Math.max(0, maxScroll) : Infinity
  return Math.min(Math.max(0, target), upper)
}
