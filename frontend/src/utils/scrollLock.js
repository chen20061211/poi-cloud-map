// 共享的 body 滚动锁（引用计数）。
//
// 为什么需要：项目里现在有两个浮层会锁背景滚动——编辑抽屉（PoiEditDrawer）
// 与任务详情抽屉（TaskDetailDrawer）。各自保存「打开前的 overflow」再还原时，
// 同时打开会互相踩：A 打开（存 ''）→ B 打开（存 'hidden'）→ A 先关（还原成 ''）
// → B 还开着但背景已经能滚了，鼠标滚轮会把抽屉后面的内容一起带走。
//
// 做法：全局只保存一次原始值，用一个计数记录有多少个浮层在锁；计数归零才还原。
// 每个浮层 lock 一次、unlock 一次即可，谁先谁后都不会提前解锁。

/**
 * 构造一个独立的滚动锁（工厂形式便于单测，不依赖真实 DOM）。
 * @param {{body:{style:object}, html:{style:object}}} target
 */
export function createScrollLock(target) {
  let depth = 0
  let savedBody = ''
  let savedHtml = ''

  return {
    lock() {
      if (depth === 0) {
        savedBody = target.body.style.overflow
        savedHtml = target.html.style.overflow
        target.body.style.overflow = 'hidden'
        target.html.style.overflow = 'hidden'
      }
      depth += 1
      return depth
    },
    unlock() {
      if (depth === 0) return 0 // 容错：未加锁就解锁不做事，绝不把别人锁的状态清掉
      depth -= 1
      if (depth === 0) {
        target.body.style.overflow = savedBody
        target.html.style.overflow = savedHtml
      }
      return depth
    },
    get depth() {
      return depth
    },
  }
}

// 浏览器环境下的全局单例；SSR / 非浏览器环境给出空实现，调用方不必判空
const sharedLock =
  typeof document !== 'undefined' && document.body && document.documentElement
    ? createScrollLock({ body: document.body, html: document.documentElement })
    : { lock: () => 0, unlock: () => 0, depth: 0 }

export function lockScroll() {
  return sharedLock.lock()
}

export function unlockScroll() {
  return sharedLock.unlock()
}
