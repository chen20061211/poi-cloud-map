/**
 * 模态浮层（编辑抽屉）的焦点陷阱工具。
 *
 * 为什么单独抽成纯模块：
 *   1. 「Tab 到最后一个元素后回到第一个」是一个纯数学问题，写成纯函数就能被 node:test
 *      覆盖首尾 / 反向 / 越界 / 空列表等边界，不必启动浏览器；
 *   2. 选择器字符串散落在组件里容易和 CSS 变更脱节，集中一处便于审查。
 */

/**
 * 可聚焦元素选择器。
 * - 排除 disabled 与 tabindex="-1"（后者可被脚本聚焦，但不参与 Tab 顺序）；
 * - 排除 hidden 类型的 input（Tab 不该停在看不见的字段上）；
 * - 显式包含 [contenteditable]，富文本区域同样属于 Tab 序列。
 */
export const focusableSelector = [
  'a[href]',
  'area[href]',
  'input:not([disabled]):not([type="hidden"])',
  'select:not([disabled])',
  'textarea:not([disabled])',
  'button:not([disabled])',
  'iframe',
  'object',
  'embed',
  '[contenteditable="true"]',
  '[tabindex]:not([tabindex="-1"])',
].join(', ')

/**
 * 计算 Tab / Shift+Tab 之后应聚焦的元素下标。
 *
 * @param {number} currentIndex 当前焦点在可聚焦列表里的下标，-1 表示焦点不在列表内
 * @param {number} total        可聚焦元素数量
 * @param {boolean} [shift]     true = Shift+Tab（反向）
 * @returns {number} 目标下标；空列表返回 -1
 *
 * 约定：
 *   - 正常情况首尾循环（最后一个再 Tab 回到第一个，第一个 Shift+Tab 回到最后一个）；
 *   - 越界下标（如 -1 或 >= total）视为「从外部进入」：正向落在第一个，反向落在最后一个；
 *   - 只有 1 个元素时永远返回 0，Tab 不再把焦点漏到背景页面。
 */
export function nextFocusIndex(currentIndex, total, shift = false) {
  if (!Number.isInteger(total) || total <= 0) return -1
  if (total === 1) return 0
  if (!Number.isInteger(currentIndex) || currentIndex < 0 || currentIndex >= total) {
    return shift ? total - 1 : 0
  }
  const delta = shift ? -1 : 1
  return (currentIndex + delta + total) % total
}

/**
 * 收集容器内当前可参与 Tab 的元素（按 DOM 顺序）。
 * 过滤掉 display:none / visibility:hidden / 零尺寸的元素，避免焦点停在不可见控件上
 * （抽屉里的「停用」「变更历史」等按钮会按状态出现或隐藏）。
 */
export function getFocusable(root) {
  if (!root || typeof root.querySelectorAll !== 'function') return []
  return Array.from(root.querySelectorAll(focusableSelector)).filter((el) => {
    if (el.hidden || el.getAttribute('aria-hidden') === 'true') return false
    if (typeof el.getClientRects === 'function' && el.getClientRects().length === 0) return false
    return true
  })
}
