// 批量操作的编排逻辑（纯函数）。
//
// 为什么抽出来：列表页的「批量停用」需要串行、分批、失败不中断、最后按原因
// 聚合。这段逻辑如果写在组件里，既没法单测，也会和 loading / toast / 选择态
// 缠在一起——一次改动就可能把「失败不中断」写成「一个失败全批停」。
// 这里只做纯计算，组件负责发请求与展示。
import { describeError } from './apiError.js'

// 409 在停用场景里不是「有人同时在抓取」，而是「这条记录在你勾选之后被人改过」。
// 复用全局 apiError 的文案会让用户以为等一会儿就好，实际必须刷新重来。
export const CONFLICT_TEXT = '该记录已被他人修改，请刷新后重试'

/** 默认每批条数：写接口逐条走乐观锁 + 审计，10 条一批既能给出进度又不至于打太久 */
export const DEFAULT_BATCH_SIZE = 10

/**
 * 把数组切成固定大小的批次。
 * size 非法（0 / 负数 / NaN）时退化为「整组一批」，保证不会返回空数组把数据丢掉。
 * @template T
 * @param {T[]} list
 * @param {number} [size]
 * @returns {T[][]}
 */
export function chunk(list, size = DEFAULT_BATCH_SIZE) {
  const arr = Array.isArray(list) ? list : []
  if (!arr.length) return []
  const n = Math.floor(Number(size))
  if (!Number.isFinite(n) || n < 1) return [arr.slice()]
  const out = []
  for (let i = 0; i < arr.length; i += n) out.push(arr.slice(i, i + n))
  return out
}

/**
 * 单条失败原因的展示文案：409 单独说明，其余交给全局 describeError。
 * @param {unknown} error axios 错误
 * @returns {string}
 */
export function batchErrorText(error) {
  const status = error?.response?.status
  if (status === 409) return CONFLICT_TEXT
  return describeError(error, '操作失败，请稍后重试')
}

/**
 * 进度文案：「正在处理 3/10」。
 * @param {number} done
 * @param {number} total
 * @returns {string}
 */
export function progressLabel(done, total) {
  const d = Math.max(0, Math.floor(Number(done) || 0))
  const t = Math.max(0, Math.floor(Number(total) || 0))
  if (!t) return '正在处理…'
  return `正在处理 ${Math.min(d, t)}/${t}`
}

/**
 * 汇总一批逐条结果。
 * @param {Array<{id:number|string,name?:string,ok:boolean,status?:number,reason?:string}>} results
 * @returns {{
 *   total:number, ok:number, failed:number, conflict:boolean,
 *   failures:Array<object>, reasons:Array<{reason:string,count:number,names:string[]}>,
 *   headline:string, reasonText:string
 * }}
 */
export function summarizeBatch(results) {
  const list = (Array.isArray(results) ? results : []).filter(Boolean)
  const failures = list.filter((r) => !r.ok)
  const ok = list.length - failures.length

  // 同原因聚合：10 条都因为 409 失败时，不该在界面里刷 10 行一样的字。
  // 用 Map 保持首次出现的顺序，比按数量排序更符合「先看到的先解释」。
  const groups = new Map()
  for (const f of failures) {
    const reason = String(f.reason || '未知原因')
    const hit = groups.get(reason)
    if (hit) {
      hit.count += 1
      if (f.name) hit.names.push(String(f.name))
    } else {
      groups.set(reason, { reason, count: 1, names: f.name ? [String(f.name)] : [] })
    }
  }
  const reasons = [...groups.values()]

  return {
    total: list.length,
    ok,
    failed: failures.length,
    conflict: failures.some((f) => f.status === 409),
    failures,
    reasons,
    headline: failures.length
      ? `成功 ${ok} 条，失败 ${failures.length} 条`
      : `成功 ${ok} 条`,
    reasonText: reasons.map((r) => `${r.reason}（${r.count} 条）`).join('；'),
  }
}
