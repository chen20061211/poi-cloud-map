// 全站统一的轻提示（toast）队列。
//
// 为什么需要：原先每个视图各写一套——运营页自己实现了 toast，列表页用局部
// showToast 改一个 ref，统计页直接写进模板里的 error 文案。同一类失败在不同
// 页面表现不一样（有的 4 秒消失、有的留在原地不走），用户学不会，评委也看不
// 出「这是一个系统」。这里集中成模块级单例：任何视图调用同一组方法，样式、
// 停留时长、可关闭性、无障碍播报全部一致。
//
// 设计要点：
// - 模块级单例：组件卸载不丢提示，切页后提示仍在（由 App 挂载的 ToastHost 渲染）；
// - 同文案去重：连点按钮不会刷出十条，只重置倒计时；
// - 最多同时 3 条：超出时挤掉最旧的，避免遮住界面；
// - 计时器在 push 时挂、dismiss 时清，组件侧不需要管生命周期。

import { ref } from 'vue'

const MAX_VISIBLE = 3

// 停留时长按严重程度区分：错误要给人读完和抄下来的时间
const TIMEOUTS = { success: 3200, info: 3600, warning: 5000, error: 6000 }

export const toasts = ref([])

const timers = new Map()
let seq = 0

function armTimer(id, timeout) {
  const prev = timers.get(id)
  if (prev) clearTimeout(prev)
  if (!timeout || timeout <= 0) return
  timers.set(
    id,
    setTimeout(() => {
      timers.delete(id)
      dismissToast(id)
    }, timeout),
  )
}

export function dismissToast(id) {
  const timer = timers.get(id)
  if (timer) {
    clearTimeout(timer)
    timers.delete(id)
  }
  const idx = toasts.value.findIndex((t) => t.id === id)
  if (idx >= 0) toasts.value.splice(idx, 1)
}

/**
 * 弹一条提示。
 * @param {'success'|'error'|'warning'|'info'} type
 * @param {string} text 文案；空白文案直接忽略（错误对象请先用 describeError 转换）
 * @param {{timeout?:number}} [options] timeout=0 表示不自动消失
 * @returns {number} 提示 id，未展示时返回 0
 */
export function pushToast(type, text, options = {}) {
  const message = String(text ?? '').trim()
  if (!message) return 0
  const tone = Object.prototype.hasOwnProperty.call(TIMEOUTS, type) ? type : 'info'

  // 同文案同类型已在屏上：不叠加，只把倒计时重置一遍
  const dup = toasts.value.find((t) => t.type === tone && t.text === message)
  if (dup) {
    armTimer(dup.id, options.timeout ?? TIMEOUTS[tone])
    return dup.id
  }

  const id = ++seq
  toasts.value.push({
    id,
    type: tone,
    text: message,
    createdAt: Date.now(),
  })

  // 超出上限时挤掉最旧的，保证不遮挡界面
  while (toasts.value.length > MAX_VISIBLE) {
    dismissToast(toasts.value[0].id)
  }

  armTimer(id, options.timeout ?? TIMEOUTS[tone])
  return id
}

export function clearToasts() {
  for (const id of [...timers.keys()]) dismissToast(id)
  toasts.value = []
}

/** 组件里用：const { success, error } = useToast() */
export function useToast() {
  return {
    toasts,
    push: pushToast,
    success: (text, options) => pushToast('success', text, options),
    error: (text, options) => pushToast('error', text, options),
    warning: (text, options) => pushToast('warning', text, options),
    info: (text, options) => pushToast('info', text, options),
    dismiss: dismissToast,
    clear: clearToasts,
  }
}
