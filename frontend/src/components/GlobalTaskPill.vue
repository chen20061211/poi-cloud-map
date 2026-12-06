<template>
  <!-- 全局采集进度胶囊（Dynamic Island 风格）：切到列表/统计页也看得见「采集还在跑」，
       只在有进行中任务时以弹性动画浮现，点击直接跳运营页看详情。 -->
  <transition name="island">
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
      <span class="tp-bar" aria-hidden="true">
        <span class="tp-bar-fill" :style="{ width: `${clampProgress(current.progress)}%` }"></span>
      </span>
    </button>
  </transition>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { getAdminToken, listCrawlTasks, streamCrawlTasks } from '../api/poi.js'
import { activeTasks, clampProgress, taskPillLabel } from '../utils/taskPill.js'

// 没填令牌时完全不轮询/不建 SSE：否则匿名请求会 401，把授权引导条误唤出来，
// 让只查数据的普通用户以为系统坏了。
const tasks = ref([])
const running = computed(() => activeTasks(tasks.value))
const current = computed(() => running.value[0] || {})
const stepText = computed(() => taskPillLabel(current.value))

// 鉴权失败后暂停：等用户在引导条里保存新令牌（poi:admin-token-saved）后自动恢复。
let authPaused = false
let streamCtrl = null
let reconnectTimer = null
let unmounted = false

async function refresh() {
  if (authPaused || unmounted) return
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
    tasks.value = []
  }
}

function stopStream() {
  if (reconnectTimer) {
    clearTimeout(reconnectTimer)
    reconnectTimer = null
  }
  if (streamCtrl) {
    streamCtrl.abort()
    streamCtrl = null
  }
}

async function connectStream() {
  stopStream()
  if (authPaused || unmounted || !getAdminToken()) return
  if (document.visibilityState === 'hidden') return
  streamCtrl = new AbortController()
  try {
    await streamCrawlTasks({
      signal: streamCtrl.signal,
      onTasks(items) {
        tasks.value = items
      },
    })
    // 服务端达到单连接窗口（90s）自然结束：短延迟无缝续连
    if (!unmounted && !authPaused && document.visibilityState === 'visible') {
      reconnectTimer = setTimeout(connectStream, 1200)
    }
  } catch (e) {
    if (e?.name === 'AbortError' || unmounted) return
    const status = e?.status
    if (status === 401 || status === 403 || status === 503) {
      authPaused = true
      tasks.value = []
      return
    }
    // SSE 断线或代理不支持时自动退回 15s 兜底轮询，稍后再尝试重连 SSE
    if (!unmounted && !authPaused && document.visibilityState === 'visible') {
      reconnectTimer = setTimeout(connectStream, 15000)
    }
  }
}

function resumeAfterTokenSaved() {
  authPaused = false
  refresh()
  connectStream()
}

function onCrawlChanged() {
  refresh()
  if (!streamCtrl) connectStream()
}

function gotoAdmin() {
  window.dispatchEvent(new CustomEvent('poi:goto-admin', { detail: { group: 'crawl' } }))
}

function onVisible() {
  if (document.visibilityState === 'visible') {
    refresh()
    connectStream()
  } else {
    stopStream()
  }
}

const POLL_MS = 15000
let timer = null

onMounted(() => {
  refresh()
  connectStream()
  timer = setInterval(refresh, POLL_MS)
  document.addEventListener('visibilitychange', onVisible)
  // 运营页触发新采集时立刻反映，不必等下一个周期
  window.addEventListener('poi:crawl-changed', onCrawlChanged)
  // 用户在引导条里保存新令牌后恢复订阅
  window.addEventListener('poi:admin-token-saved', resumeAfterTokenSaved)
})

onBeforeUnmount(() => {
  unmounted = true
  stopStream()
  if (timer) clearInterval(timer)
  document.removeEventListener('visibilitychange', onVisible)
  window.removeEventListener('poi:crawl-changed', onCrawlChanged)
  window.removeEventListener('poi:admin-token-saved', resumeAfterTokenSaved)
})
</script>

<style scoped>
/* 顶栏下方右侧：Dynamic Island 风格深色磨砂胶囊，高对比度且不抢地图视觉 */
.task-pill {
  position: fixed;
  top: 68px;
  right: 14px;
  z-index: 45;
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 8px 15px 10px;
  border: 1px solid rgba(255, 255, 255, 0.14);
  border-radius: var(--radius-pill);
  background: linear-gradient(180deg, rgba(17, 24, 39, 0.94) 0%, rgba(11, 18, 32, 0.96) 100%);
  box-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.14),
    0 8px 24px rgba(11, 18, 32, 0.28),
    0 2px 6px rgba(11, 18, 32, 0.18);
  color: #f8fafc;
  font-size: 12.5px;
  font-weight: 500;
  cursor: pointer;
  overflow: hidden;
  transition: transform 0.22s var(--ease-spring), box-shadow 0.22s var(--ease-spring), background 0.18s ease;
}

.task-pill:hover {
  background: linear-gradient(180deg, rgba(24, 34, 54, 0.96) 0%, rgba(15, 23, 42, 0.98) 100%);
  transform: translateY(-1px) scale(1.015);
  box-shadow:
    inset 0 1px 0 rgba(255, 255, 255, 0.2),
    0 12px 28px rgba(11, 18, 32, 0.34),
    0 3px 8px rgba(11, 18, 32, 0.2);
}

.task-pill:active {
  transform: scale(0.97);
}
.task-pill:focus-visible { outline: 2px solid var(--brand-400); outline-offset: 2px; }

.tp-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: #38bdf8;
  box-shadow: 0 0 8px rgba(56, 189, 248, 0.75);
  animation: tp-pulse 1.4s ease-in-out infinite;
}

@keyframes tp-pulse {
  0%, 100% { opacity: 1; transform: scale(1); }
  50% { opacity: 0.45; transform: scale(0.8); }
}

.tp-text { display: inline-flex; align-items: baseline; gap: 6px; }
.tp-more { font-size: 11px; color: #94a3b8; }
.tp-step { color: #cbd5e1; max-width: 160px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.tp-pct { font-variant-numeric: tabular-nums; font-weight: 600; color: #7dd3fc; }

.tp-bar {
  position: absolute;
  left: 14px;
  right: 14px;
  bottom: 3px;
  height: 2.5px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.14);
  overflow: hidden;
}

.tp-bar-fill {
  display: block;
  height: 100%;
  border-radius: 999px;
  background: linear-gradient(90deg, #38bdf8 0%, #60a5fa 100%);
  transition: width 0.45s var(--ease-spring);
}

.island-enter-active,
.island-leave-active {
  transition: transform 0.34s var(--ease-bounce), opacity 0.22s ease;
}
.island-enter-from,
.island-leave-to {
  opacity: 0;
  transform: translateY(-10px) scale(0.88);
}

/* 尊重系统的「减少动效」偏好：呼吸点改为常亮，关闭弹性过渡 */
@media (prefers-reduced-motion: reduce) {
  .tp-dot { animation: none; }
  .island-enter-active,
  .island-leave-active { transition: none !important; }
}

@media (max-width: 720px) {
  .task-pill { top: 96px; right: 10px; font-size: 12px; }
  .tp-step { max-width: 92px; }
}
</style>
