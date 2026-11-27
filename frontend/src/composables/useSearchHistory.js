// 本地搜索历史（最多保留 5 条，存 localStorage，免登录可用）。
import { ref } from 'vue'

const HISTORY_KEY = 'poiYuntuSearchHistory:v1'
const MAX_HISTORY = 5

function readHistory() {
  try {
    if (typeof localStorage === 'undefined') return []
    const raw = localStorage.getItem(HISTORY_KEY)
    const arr = raw ? JSON.parse(raw) : []
    return Array.isArray(arr) ? arr.filter((x) => typeof x === 'string' && x.trim()) : []
  } catch {
    return []
  }
}

function writeHistory(list) {
  try {
    if (typeof localStorage !== 'undefined') {
      localStorage.setItem(HISTORY_KEY, JSON.stringify(list))
    }
  } catch { /* ignore */ }
}

const history = ref(readHistory())

function addHistory(keyword) {
  const clean = String(keyword || '').trim()
  if (!clean) return
  history.value = [clean, ...history.value.filter((x) => x !== clean)].slice(0, MAX_HISTORY)
  writeHistory(history.value)
}

function clearHistory() {
  history.value = []
  writeHistory([])
}

export function useSearchHistory() {
  return { history, addHistory, clearHistory }
}
