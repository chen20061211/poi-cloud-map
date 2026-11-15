// 全局进度胶囊的取数与格式化逻辑（纯函数，便于单测）。
//
// 抽出来的原因：任务状态文案与百分比是「一眼判断采集是否还在跑」的唯一依据，
// 后端把 pending / running / done / failed / cancelled 混在一个列表里返回，
// 一旦把 done 也算成「进行中」，胶囊会永远挂着不消失，比没有还糟。

const ACTIVE_STATUS = new Set(['pending', 'running', 'cancelling'])

/** 从任务列表里挑出真正还在跑的任务（pending / running / cancelling）。 */
export function activeTasks(tasks) {
  if (!Array.isArray(tasks)) return []
  return tasks.filter((t) => t && ACTIVE_STATUS.has(String(t.status || '')))
}

/** 百分比归一到 0~100 的整数；脏数据（null / NaN / 超范围）一律夹紧，不显示 NaN%。 */
export function clampProgress(value) {
  const n = Number(value)
  if (!Number.isFinite(n)) return 0
  return Math.min(100, Math.max(0, Math.round(n)))
}

/** 胶囊文案：优先展示当前步骤，缺省时按状态给一句中文兜底。 */
export function taskPillLabel(task) {
  if (!task) return ''
  const step = String(task.current_step || '').trim()
  if (step) return step
  if (task.status === 'pending') return '排队中'
  if (task.status === 'cancelling') return '正在停止'
  return '准备中'
}
