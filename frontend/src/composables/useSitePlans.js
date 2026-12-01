// 选址方案草稿箱：把「框选评估」与「选点商圈测算」的实时聚合结果存成可对比的候选方案，
// 持久化在 localStorage（无需后端建表），支持跨方案对比潜力分与一键飞回地图重现。
import { ref } from 'vue'

const STORAGE_KEY = 'poiSitePlans_v1'
export const MAX_SITE_PLANS = 6

function loadPlans() {
  try {
    if (typeof localStorage === 'undefined') return []
    const raw = localStorage.getItem(STORAGE_KEY)
    const parsed = raw ? JSON.parse(raw) : []
    return Array.isArray(parsed) ? parsed.slice(0, MAX_SITE_PLANS) : []
  } catch {
    return []
  }
}

const sitePlans = ref(loadPlans())
const planDrawerOpen = ref(false)

function persist() {
  try {
    if (typeof localStorage !== 'undefined') {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(sitePlans.value))
    }
  } catch {
    // 隐私模式或配额满时忽略持久化失败
  }
}

export function useSitePlans() {
  function savePlan(plan) {
    if (!plan || !plan.label) return { action: 'invalid' }
    if (sitePlans.value.length >= MAX_SITE_PLANS) {
      return { action: 'full', max: MAX_SITE_PLANS }
    }
    const id = `plan_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`
    const entry = {
      id,
      createdAt: new Date().toISOString(),
      ...plan,
    }
    sitePlans.value = [entry, ...sitePlans.value].slice(0, MAX_SITE_PLANS)
    persist()
    return { action: 'saved', count: sitePlans.value.length, entry }
  }

  function removePlan(id) {
    sitePlans.value = sitePlans.value.filter((p) => p.id !== id)
    persist()
    if (!sitePlans.value.length) planDrawerOpen.value = false
  }

  function clearPlans() {
    sitePlans.value = []
    planDrawerOpen.value = false
    persist()
  }

  return {
    sitePlans,
    planDrawerOpen,
    MAX_SITE_PLANS,
    savePlan,
    removePlan,
    clearPlans,
  }
}
