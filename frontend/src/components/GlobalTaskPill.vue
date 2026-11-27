<template>
  <!-- 全局采集进度胶囊：切到列表/统计页也看得见「采集还在跑」，不用回运营页确认。
       只在有进行中任务时出现，点击直接跳运营页看详情。 -->
  <button
    v-if="running.length"
    class="task-pill"
    data-overlay
    type="button"
    :title="`任务 #${current.id} ${stepText}，点击查看详情`"
    @click="gotoAdmin"
  >
    <span class="tp-dot" aria-hidden="true"></span>
    <span class="tp-text">
      采集进行中
      <span v-if="running.length > 1" class="tp-more">＋{{ running.length - 1 }}</span>
      <span class="tp-step">{{ stepText }}</span>
    </span>
    <span class="tp-pct">{{ clampProgress(current.progress) }}%</span>
  </button>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { getAdminToken, listCrawlTasks } from '../api/poi.js'
import { activeTasks, clampProgress, taskPillLabel } from '../utils/taskPill.js'

// 没填令牌时完全不轮询：否则匿名请求会 401，把授权引导条误唤出来，
// 让只查数据的普通用户以为系统坏了。
const tasks = ref([])
const running = computed(() => activeTasks(tasks.value))
const current = computed(() => running.value[0] || {})
const stepText = computed(() => taskPillLabel(current.value))

// 鉴权失败后暂停轮询：令牌无效时每 15s 一次 401，既刷日志又会让授权引导条
// 反复出现。等用户在引导条里保存新令牌（poi:admin-token-saved）后自动恢复。
let authPaused = false

async function refresh() {
  if (authPaused) return
  if (!getAdminToken()) {
    tasks.value = []
    return
  }
  if (document.visibilityState === 'hidden') return
  try {
    const res = await listCrawlTasks()
    tasks.value = res.items || []
  } catch (e) {
    const status = e?.response?.status
    if (status === 401 || status === 403 || status === 503) authPaused = true
    // 进度胶囊属于锦上添花，失败就静默（真正的鉴权问题由 TokenBanner 集中引导）
    tasks.value = []
  }
}

function resumeAfterTokenSaved() {
  authPaused = false
  refresh()
}

function gotoAdmin() {
  window.dispatchEvent(new CustomEvent('poi:goto-admin', { detail: { group: 'crawl' } }))
}

function onVisible() {
  if (document.visibilityState === 'visible') refresh()
}

const POLL_MS = 15000
let timer = null

onMounted(() => {
  refresh()
  timer = setInterval(refresh, POLL_MS)
  document.addEventListener('visibilitychange', onVisible)
  // 运营页触发新采集时立刻反映，不必等下一个 15s 周期
  window.addEventListener('poi:crawl-changed', refresh)
  // 用户在引导条里保存新令牌后恢复轮询
  window.addEventListener('poi:admin-token-saved', resumeAfterTokenSaved)
})

onBeforeUnmount(() => {
  if (timer) clearInterval(timer)
  document.removeEventListener('visibilitychange', onVisible)
  window.removeEventListener('poi:crawl-changed', refresh)
  window.removeEventListener('poi:admin-token-saved', resumeAfterTokenSaved)
})
</script>

<style scoped>
/* 顶栏下方右侧：地图视图与抽屉视图的这块区域都是空的，不抢内容 */
.task-pill {
  position: fixed;
  top: 68px;
  right: 14px;
  z-index: 45;
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 7px 14px;
  border: 1px solid rgba(37, 99, 235, 0.35);
  border-radius: var(--radius-pill);
  background: linear-gradient(180deg, #ffffff 0%, #eef4ff 100%);
  box-shadow: 0 2px 8px rgba(37, 99, 235, 0.16), var(--shadow-1);
  color: var(--brand-600);
  font-size: 12.5px;
  font-weight: 500;
  cursor: pointer;
  transition: transform 0.16s var(--ease-out), box-shadow 0.16s var(--ease-out), background 0.16s ease;
}

.task-pill:hover {
  background: linear-gradient(180deg, #ffffff 0%, #e1ecff 100%);
  transform: translateY(-1px);
  box-shadow: 0 4px 12px rgba(37, 99, 235, 0.22), var(--shadow-1);
}
.task-pill:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; }

.tp-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--brand);
  animation: tp-pulse 1.4s ease-in-out infinite;
}

@keyframes tp-pulse {
  0%, 100% { opacity: 1; transform: scale(1); }
  50% { opacity: 0.45; transform: scale(0.8); }
}

.tp-text { display: inline-flex; align-items: baseline; gap: 6px; }
.tp-more { font-size: 11px; color: var(--t3); }
.tp-step { color: var(--t2); max-width: 160px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.tp-pct { font-variant-numeric: tabular-nums; font-weight: 600; }

/* 尊重系统的「减少动效」偏好：呼吸点改为常亮 */
@media (prefers-reduced-motion: reduce) {
  .tp-dot { animation: none; }
}

@media (max-width: 720px) {
  .task-pill { top: 96px; right: 10px; font-size: 12px; }
  .tp-step { max-width: 92px; }
}
</style>
