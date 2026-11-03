<template>
  <div class="center">
    <!-- 顶部：工具条 -->
    <div class="toolbar">
      <div class="live" :class="{ off: !healthy }">
        <span class="dot"></span>
        {{ healthy ? (realtimeOn ? '实时同步中' : '轮询同步中') : '服务离线' }}
        <span class="sep">·</span>
        <span class="updated">更新于 {{ lastUpdated }}</span>
      </div>
      <button class="btn btn-ghost" :disabled="loading" @click="load">
        <svg class="spin" v-if="loading" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round">
          <path d="M12 3a9 9 0 1 0 9 9" />
        </svg>
        <svg v-else viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M21 12a9 9 0 1 1-2.6-6.3M21 3v6h-6" />
        </svg>
        刷新
      </button>
    </div>

    <!-- 控制台指标带 -->
    <div class="metrics">
      <div class="metric">
        <span class="m-label"><i style="--c: #3370ff"></i>消息总量</span>
        <span class="m-value">{{ total }}</span>
      </div>
      <div class="metric">
        <span class="m-label"><i style="--c: #ff8800"></i>待处理</span>
        <span class="m-value warn">{{ pendingCount }}</span>
      </div>
      <div class="metric">
        <span class="m-label"><i style="--c: #00b42a"></i>已回复</span>
        <span class="m-value ok">{{ repliedCount }}</span>
      </div>
      <div class="metric rate">
        <div class="m-rate-head">
          <span class="m-label"><i style="--c: #7b61ff"></i>处理率</span>
          <span class="m-rate-num">{{ rate }}<small>%</small></span>
        </div>
        <div class="m-bar"><i :style="{ width: rate + '%' }"></i></div>
        <span class="m-rate-cap">{{ total ? `${repliedCount} / ${total} 条已完成闭环` : '暂无消息' }}</span>
      </div>
    </div>

    <!-- 实时信号枢纽 -->
    <LiveFlow :counts="flowCounts" />

    <!-- 筛选：平台 tabs + 状态分段 -->
    <div class="filters">
      <div class="tabs">
        <button v-for="t in platformTabs" :key="t.key" class="tab" :class="{ active: platform === t.key }"
          @click="setPlatform(t.key)">
          {{ t.name }}
          <span class="count">{{ t.count }}</span>
        </button>
      </div>
      <div class="seg">
        <button v-for="s in statusTabs" :key="s.key" class="seg-item" :class="{ active: status === s.key }"
          @click="setStatus(s.key)">
          {{ s.name }}
        </button>
      </div>
    </div>

    <!-- 消息流 -->
    <div v-if="loading && !items.length" class="empty">
      <div class="empty-icon spin-big">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
          <path d="M12 3a9 9 0 1 0 9 9" />
        </svg>
      </div>
      <p>正在加载消息…</p>
    </div>

    <div v-else-if="!items.length" class="empty">
      <div class="empty-icon" :class="{ err: !healthy }">
        <svg v-if="!healthy" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">
          <path d="M12 9v4M12 17h.01M10.3 3.9L1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z" />
        </svg>
        <svg v-else viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">
          <path d="M4 6h16a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H8l-4 3v-3H4a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2z" />
          <path d="M8 10.5h8M8 14h5" />
        </svg>
      </div>
      <template v-if="!healthy">
        <p class="empty-title">服务暂时无法连接</p>
        <p class="empty-desc">无法获取消息数据，请检查后端服务是否正常运行</p>
        <button class="btn btn-primary retry-btn" @click="load">重新连接</button>
      </template>
      <template v-else>
        <p class="empty-title">暂无符合条件的消息</p>
        <p class="empty-desc">向飞书机器人或微信测试号发送一条消息，稍候即可在此看到</p>
      </template>
    </div>

    <transition-group name="list" tag="div" class="stream" v-else>
      <MessageCard v-for="m in items" :key="m.id" :m="m" :ai-enabled="aiEnabled" @replied="onReplied" />
    </transition-group>

    <!-- 回复成功确认 -->
    <transition name="toast">
      <div v-if="toast" class="toast" role="status">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round">
          <path d="M20 6L9 17l-5-5" />
        </svg>
        {{ toast }}
      </div>
    </transition>
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { fetchMessages, getHealth } from '../api/index.js'
import { createRealtimeClient } from '../api/realtime.js'
import LiveFlow from '../components/LiveFlow.vue'
import MessageCard from '../components/MessageCard.vue'

const items = ref([])
const loading = ref(false)
const platform = ref('')
const status = ref('')
const healthy = ref(true)
const lastUpdated = ref('—')
const aiEnabled = ref(false)
const realtimeOn = ref(false)

let timer = null
let toastTimer = null
let realtime = null
const toast = ref('')

const total = computed(() => items.value.length)
const pendingCount = computed(() => items.value.filter((m) => m.status !== 'replied').length)
const repliedCount = computed(() => items.value.filter((m) => m.status === 'replied').length)
const rate = computed(() => (total.value ? Math.round((repliedCount.value / total.value) * 100) : 0))

const platformTabs = computed(() => {
  const by = (k) => items.value.filter((m) => m.platform === k).length
  return [
    { key: '', name: '全部', count: total.value },
    { key: 'feishu', name: '飞书', count: by('feishu') },
    { key: 'wechat', name: '微信', count: by('wechat') },
    { key: 'dingtalk', name: '钉钉', count: by('dingtalk') },
  ]
})

const statusTabs = [
  { key: '', name: '全部' },
  { key: 'received', name: '待处理' },
  { key: 'replied', name: '已回复' },
]

const flowCounts = computed(() => {
  const by = (k) => items.value.filter((m) => m.platform === k).length
  return {
    feishu: by('feishu'),
    wechat: by('wechat'),
    dingtalk: by('dingtalk'),
    total: total.value,
    pending: pendingCount.value,
    replied: repliedCount.value,
  }
})

async function load() {
  loading.value = true
  try {
    const data = await fetchMessages({ platform: platform.value, status: status.value })
    items.value = data.items || []
    healthy.value = true
  } catch {
    healthy.value = false
  } finally {
    loading.value = false
    lastUpdated.value = new Date().toLocaleTimeString('zh-CN', { hour12: false })
  }
}

function setPlatform(k) {
  platform.value = k
  load()
}

function setStatus(k) {
  status.value = k
  load()
}

async function onReplied() {
  await load()
  // 成功确认反馈：短暂提示后自动消失
  toast.value = '回复已发送，已回传平台'
  clearTimeout(toastTimer)
  toastTimer = setTimeout(() => (toast.value = ''), 2600)
}

onMounted(() => {
  load()
  // 检查后端健康状态（含 AI 能力开关）+ 轮询兜底
  getHealth()
    .then((h) => {
      healthy.value = true
      aiEnabled.value = !!h.ai_enabled
    })
    .catch(() => (healthy.value = false))
  timer = setInterval(load, 15000)

  // WebSocket 实时推送：收到新消息事件立即刷新（轮询仅作兜底）
  realtime = createRealtimeClient({
    onEvent: (event) => {
      if (event === 'new_message') load()
    },
    onStatus: (on) => {
      realtimeOn.value = on
    },
  })
})

onUnmounted(() => {
  clearInterval(timer)
  clearTimeout(toastTimer)
  realtime?.close()
})
</script>

<style scoped>
.center {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

/* 工具条 */
.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.live {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  font-size: 12.5px;
  color: var(--t2);
  background: var(--surface);
  border: 1px solid var(--border);
  padding: 6px 13px;
  border-radius: 999px;
}

.live .dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--success);
  animation: pulse 1.8s ease infinite;
}

.live.off .dot {
  background: var(--danger);
  animation: none;
}

.live .sep,
.live .updated {
  color: var(--t3);
}

@keyframes pulse {
  0%,
  100% {
    box-shadow: 0 0 0 0 rgba(0, 180, 42, 0.45);
  }
  50% {
    box-shadow: 0 0 0 5px rgba(0, 180, 42, 0);
  }
}

/* 控制台指标带：去卡片化，等宽大数字 + 细分隔线 */
.metrics {
  display: flex;
  align-items: stretch;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  box-shadow: var(--shadow-1);
  animation: fade-up 0.4s ease both;
}

.metric {
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 20px 26px;
  min-width: 0;
}

.metric + .metric {
  border-left: 1px solid var(--border);
}

.m-label {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  font-size: 12px;
  color: var(--t3);
  letter-spacing: 0.3px;
  white-space: nowrap;
}

.m-label i {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--c);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--c) 18%, transparent);
}

.m-value {
  font-family: var(--mono);
  font-size: 36px;
  font-weight: 700;
  line-height: 1;
  font-variant-numeric: tabular-nums;
  letter-spacing: -1px;
}

.m-value.warn {
  color: var(--warning);
}

.m-value.ok {
  color: var(--success);
}

/* 处理率：主焦点 */
.metric.rate {
  flex: 1.4;
  justify-content: center;
}

.m-rate-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
}

.m-rate-num {
  font-family: var(--mono);
  font-size: 44px;
  font-weight: 700;
  line-height: 1;
  letter-spacing: -2px;
  color: var(--t1);
  font-variant-numeric: tabular-nums;
}

.m-rate-num small {
  font-size: 18px;
  font-weight: 600;
  color: var(--t3);
  letter-spacing: 0;
}

.m-bar {
  height: 6px;
  border-radius: 3px;
  background: #edf0f5;
  overflow: hidden;
}

.m-bar i {
  display: block;
  height: 100%;
  border-radius: 3px;
  background: linear-gradient(90deg, #7b61ff, #9c8bff);
  transition: width 0.6s cubic-bezier(0.22, 1, 0.36, 1);
}

.m-rate-cap {
  font-size: 11.5px;
  color: var(--t3);
  font-variant-numeric: tabular-nums;
}

/* 筛选 */
.filters {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.tabs {
  display: flex;
  gap: 6px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 4px;
}

.tab {
  padding: 6px 14px;
  border-radius: 7px;
  background: transparent;
  color: var(--t2);
  font-size: 13px;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  transition: all 0.15s ease;
}

.tab:hover {
  color: var(--brand);
}

.tab.active {
  background: var(--brand-50);
  color: var(--brand);
  font-weight: 600;
}

.tab .count {
  font-size: 11px;
  padding: 1px 6px;
  border-radius: 999px;
  background: #eef0f4;
  color: var(--t3);
  font-variant-numeric: tabular-nums;
}

.tab.active .count {
  background: var(--brand-100);
  color: var(--brand);
}

.seg {
  display: flex;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 4px;
  gap: 4px;
}

.seg-item {
  padding: 6px 13px;
  border-radius: 7px;
  background: transparent;
  color: var(--t2);
  font-size: 13px;
  transition: all 0.15s ease;
}

.seg-item.active {
  background: var(--t1);
  color: #fff;
  font-weight: 500;
}

/* 消息流 */
.stream {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

/* 列表过渡 */
.list-move {
  transition: transform 0.3s ease;
}

/* 空状态 */
.empty {
  background: var(--surface);
  border: 1px dashed var(--border);
  border-radius: var(--radius);
  padding: 64px 0;
  text-align: center;
  color: var(--t3);
}

.empty-icon {
  width: 64px;
  height: 64px;
  margin: 0 auto 16px;
  border-radius: 18px;
  background: var(--brand-50);
  color: var(--brand);
  display: grid;
  place-items: center;
}

.empty-icon svg {
  width: 30px;
  height: 30px;
}

.spin-big {
  animation: spin 1s linear infinite;
}

.empty-title {
  font-size: 15px;
  color: var(--t2);
  font-weight: 600;
  margin-bottom: 6px;
}

.empty-desc {
  font-size: 12.5px;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

.empty-icon.err {
  background: #fff1ec;
  color: var(--danger);
}

.retry-btn {
  margin-top: 16px;
}

/* 成功 toast */
.toast {
  position: fixed;
  top: 22px;
  right: 26px;
  z-index: 50;
  display: flex;
  align-items: center;
  gap: 8px;
  background: #0f151f;
  color: #fff;
  font-size: 13px;
  padding: 11px 18px;
  border-radius: 10px;
  box-shadow: var(--shadow-2);
}

.toast svg {
  width: 15px;
  height: 15px;
  color: #4ade80;
}

.toast-enter-active,
.toast-leave-active {
  transition: all 0.25s ease;
}

.toast-enter-from,
.toast-leave-to {
  opacity: 0;
  transform: translateY(-8px);
}

@media (max-width: 900px) {
  .metrics {
    flex-wrap: wrap;
  }

  .metric {
    flex: 1 1 40%;
    padding: 16px 20px;
  }

  .metric + .metric {
    border-left: none;
  }

  .metric:nth-child(even) {
    border-left: 1px solid var(--border);
  }

  .metric:nth-child(n + 3) {
    border-top: 1px solid var(--border);
  }
}
</style>
