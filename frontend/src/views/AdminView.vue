<template>
  <div class="admin-view">
    <!-- 页面内操作反馈条（替代 alert） -->
    <div v-if="toast" class="toast" :class="toast.type" role="status">
      <span>{{ toast.text }}</span>
      <button class="toast-close" aria-label="关闭提示" @click="toast = null">×</button>
    </div>

    <!-- 抓取控制 -->
    <div class="panel">
      <h4>数据抓取</h4>
      <div class="crawl-controls">
        <select v-model="crawlCategory" class="inp" aria-label="抓取类别">
          <option value="bank">银行网点</option>
          <option value="community">小区</option>
        </select>
        <button
          class="btn btn-primary"
          :disabled="crawling || polling"
          :title="crawling || polling ? '任务进行中，请稍候' : '手动触发抓取'"
          @click="doCrawl"
        >
          {{ crawling ? '启动中…' : polling ? '抓取中…' : '手动触发抓取' }}
        </button>
      </div>
      <p class="hint">定时自动抓取由后端调度器驱动，也支持此处手动触发。</p>

      <!-- 抓取任务进度（轻量轮询期间显示） -->
      <div v-if="crawlProgress" class="progress-bar" role="status" aria-live="polite">
        <span class="spinner"></span> {{ crawlProgress }}
      </div>

      <!-- 抓取任务历史 -->
      <div class="task-list" v-if="tasks.length" role="list" aria-label="抓取任务历史">
        <div v-for="t in tasks" :key="t.id" class="task-row" role="listitem">
          <span class="t-cat">{{ t.category === 'bank' ? '银行' : '小区' }}</span>
          <span class="t-status" :class="t.status">{{ statusText(t.status) }}</span>
          <span class="t-count">新增 {{ t.new_count }} / 共 {{ t.total_count }}</span>
          <span class="t-time">{{ fmtTime(t.created_at) }}</span>
        </div>
      </div>
      <!-- 任务列表：加载 / 错误 / 空 -->
      <p v-if="tasksLoading" class="state-line" role="status">正在加载任务记录…</p>
      <div v-else-if="tasksError" class="state-line err" role="alert">
        <span>{{ tasksError }}</span>
        <button class="btn btn-ghost" title="重新加载任务列表" @click="loadTasks">重试</button>
      </div>
      <p v-else-if="!tasks.length" class="state-line empty">还没有抓取记录，点击上方按钮触发一次吧</p>
    </div>

    <!-- 新增 POI：用户发现系统里没有的银行/小区，提交后进审核队列；
         审核通过会自动按该名称重新抓取，把真实坐标与字段补进来 -->
    <div class="panel">
      <h4>新增 POI 申请</h4>
      <div class="new-controls">
        <select v-model="newType" class="inp sel" aria-label="新增类别">
          <option value="new_bank">新增银行</option>
          <option value="new_community">新增小区</option>
        </select>
        <input
          v-model="newName"
          class="inp"
          maxlength="200"
          placeholder="输入银行或小区名称，如「招商银行科技园支行」"
          aria-label="名称"
          @keyup.enter="doSubmitNew"
        />
        <button
          class="btn btn-primary"
          :disabled="newSubmitting || !newName.trim()"
          title="提交后进入审核队列"
          @click="doSubmitNew"
        >
          {{ newSubmitting ? '提交中…' : '提交申请' }}
        </button>
      </div>
      <input
        v-model="newNote"
        class="inp full"
        maxlength="500"
        placeholder="补充说明（可选）：地址、所属区县等，便于审核判断"
        aria-label="补充说明"
      />
      <p class="hint">提交后进入审核队列；审核通过会按该名称自动重新抓取，不会被手工录入的脏数据污染主表。</p>
    </div>

    <!-- 审核队列 -->
    <div class="panel">
      <h4>纠错审核队列</h4>
      <div class="correction-list" role="list" aria-label="纠错审核队列">
        <div v-for="c in corrections" :key="c.id" class="correction-item" role="listitem">
          <div class="corr-main">
            <span class="corr-name">{{ c.poi_name || '（新POI）' }}</span>
            <span class="corr-field">{{ targetText(c.target_type) }}</span>
            <span class="corr-new">→ {{ c.new_value }}</span>
          </div>
          <p class="corr-note" v-if="c.note">{{ c.note }}</p>

          <!-- AI 审核建议：后端返回 ai_suggestion，有值才显示；来源由返回文本自带 -->
          <div v-if="c.ai_suggestion" class="ai-suggestion">
            <span class="ai-label">AI 审核建议</span>
            <span class="ai-text">{{ c.ai_suggestion }}</span>
          </div>

          <div class="corr-actions">
            <template v-if="c.status === 'pending'">
              <button class="btn ok" :disabled="reviewingId === c.id" title="通过该纠错" @click="review(c.id, true)">通过</button>
              <button class="btn reject" :disabled="reviewingId === c.id" title="拒绝该纠错" @click="review(c.id, false)">拒绝</button>
              <!-- 审核按钮旁显示当前状态 -->
              <span class="corr-status-text">当前状态：{{ statusText(c.status) }}</span>
            </template>
            <span v-else class="corr-status" :class="c.status">{{ statusText(c.status) }}</span>
          </div>
        </div>
        <!-- 审核队列：加载 / 错误 / 空 -->
        <p v-if="corrLoading" class="state-line" role="status">正在加载审核队列…</p>
        <div v-else-if="corrError" class="state-line err" role="alert">
          <span>{{ corrError }}</span>
          <button class="btn btn-ghost" title="重新加载审核队列" @click="loadCorrections">重试</button>
        </div>
        <p v-else-if="!corrections.length" class="state-line empty">审核队列是空的，暂时没有待处理的纠错</p>
      </div>
    </div>

    <!-- 数据版本记录：每次抓取 / 纠错对主表的影响条数，闭环可追溯 -->
    <div class="panel">
      <h4>数据版本记录</h4>
      <div class="version-list" v-if="versions.length" role="list" aria-label="数据版本记录">
        <div v-for="v in versions" :key="v.id" class="version-row" role="listitem">
          <span class="v-src" :class="v.source">{{ sourceText(v.source) }}</span>
          <span class="v-cat">{{ categoryText(v.category) }}</span>
          <span class="v-count">{{ v.record_count }} 条</span>
          <span class="v-time">{{ fmtTime(v.created_at) }}</span>
        </div>
      </div>
      <p v-if="verLoading" class="state-line" role="status">正在加载版本记录…</p>
      <p v-else-if="!versions.length" class="state-line empty">暂无版本记录</p>
    </div>
  </div>
</template>

<script setup>
import { ref, onMounted, onBeforeUnmount } from 'vue'
import { triggerCrawl, listCrawlTasks, fetchCorrections, reviewCorrection, submitCorrection, fetchDataVersions } from '../api/poi.js'

const crawlCategory = ref('bank')
const crawling = ref(false)
const polling = ref(false)
const crawlProgress = ref('')
const tasks = ref([])
const tasksLoading = ref(false)
const tasksError = ref('')
const corrections = ref([])
const corrLoading = ref(false)
const corrError = ref('')
const reviewingId = ref(null)
const toast = ref(null)

// 新增 POI 表单
const newType = ref('new_bank')
const newName = ref('')
const newNote = ref('')
const newSubmitting = ref(false)

// 数据版本记录
const versions = ref([])
const verLoading = ref(false)

const POLL_INTERVAL = 3000 // 轮询间隔 3s
const POLL_MAX = 8 // 最多轮询 8 次
let pollTimer = null
let pollCount = 0
let toastTimer = null

onMounted(() => {
  loadTasks()
  loadCorrections()
  loadVersions()
})

onBeforeUnmount(() => {
  // 组件卸载时清理定时器，避免内存泄漏
  stopPolling()
  if (toastTimer) clearTimeout(toastTimer)
})

function showToast(typeText, text) {
  toast.value = { type: typeText, text }
  if (toastTimer) clearTimeout(toastTimer)
  toastTimer = setTimeout(() => { toast.value = null }, 4000)
}

async function loadTasks() {
  tasksLoading.value = true
  tasksError.value = ''
  try {
    const res = await listCrawlTasks()
    tasks.value = res.items || []
  } catch (e) {
    tasksError.value = '任务列表加载失败：' + (e?.message || '网络异常，请稍后重试')
  } finally {
    tasksLoading.value = false
  }
}

async function loadCorrections() {
  corrLoading.value = true
  corrError.value = ''
  try {
    const res = await fetchCorrections()
    corrections.value = res.items || []
  } catch (e) {
    corrError.value = '审核队列加载失败：' + (e?.message || '网络异常，请稍后重试')
  } finally {
    corrLoading.value = false
  }
}

async function doCrawl() {
  if (crawling.value || polling.value) return
  crawling.value = true
  crawlProgress.value = ''
  try {
    await triggerCrawl({ category: crawlCategory.value })
    showToast('success', '抓取任务已启动，正在跟踪进度')
    await loadTasks() // 立即拉一次，拿到最新任务
    startPolling() // 启动轻量轮询跟踪进度
  } catch (e) {
    showToast('error', '抓取启动失败：' + (e?.message || '请稍后重试'))
  } finally {
    crawling.value = false
  }
}

// 启动轮询：每 3s 拉一次任务列表，最多 8 次或最新任务不再 running
function startPolling() {
  stopPolling()
  polling.value = true
  pollCount = 0
  crawlProgress.value = '抓取进行中，正在同步任务状态…'
  pollTimer = setTimeout(pollOnce, POLL_INTERVAL)
}

function stopPolling() {
  if (pollTimer) {
    clearTimeout(pollTimer)
    pollTimer = null
  }
}

async function pollOnce() {
  try {
    const res = await listCrawlTasks()
    tasks.value = res.items || []
    // 任务列表按时间倒序，取最新一条判断状态
    const latest = tasks.value[0]
    const status = latest?.status
    if (status && status !== 'running' && status !== 'pending') {
      finishPolling(status)
      return
    }
    pollCount += 1
    crawlProgress.value = `抓取进行中…（已同步 ${pollCount}/${POLL_MAX} 次）`
    if (pollCount >= POLL_MAX) {
      finishPolling('running', true)
      return
    }
    pollTimer = setTimeout(pollOnce, POLL_INTERVAL)
  } catch (e) {
    finishPolling('', false, '任务状态同步失败：' + (e?.message || '网络异常，请稍后重试'))
  }
}

function finishPolling(status, timeout = false, errMsg = '') {
  stopPolling()
  polling.value = false
  crawlProgress.value = ''
  if (errMsg) showToast('error', errMsg)
  else if (timeout) showToast('info', '任务仍在运行，可在任务列表继续查看进度')
  else if (status === 'done') showToast('success', '抓取任务已完成')
  else if (status === 'failed') showToast('error', '抓取任务执行失败，请查看任务列表')
}

async function loadVersions() {
  verLoading.value = true
  try {
    const res = await fetchDataVersions(20)
    versions.value = res.items || []
  } catch (e) {
    versions.value = []
  } finally {
    verLoading.value = false
  }
}

// 提交「新增 POI」：进入审核队列，审核通过后由后端触发重新抓取
async function doSubmitNew() {
  const name = newName.value.trim()
  if (!name || newSubmitting.value) return
  newSubmitting.value = true
  try {
    await submitCorrection({
      target_type: newType.value,
      poi_name: name,
      new_value: name,
      note: newNote.value.trim(),
    })
    showToast('success', '申请已提交，等待审核')
    newName.value = ''
    newNote.value = ''
    await loadCorrections()
  } catch (e) {
    showToast('error', '提交失败：' + (e?.response?.data?.detail || e?.message || '请稍后重试'))
  } finally {
    newSubmitting.value = false
  }
}

async function review(id, approve) {
  if (reviewingId.value !== null) return
  reviewingId.value = id
  try {
    await reviewCorrection(id, approve)
    showToast('success', approve ? '已通过该纠错' : '已拒绝该纠错')
    await loadCorrections()
    await loadVersions() // 审核会写 data_versions，同步刷新留痕
  } catch (e) {
    showToast('error', '审核操作失败：' + (e?.message || '请稍后重试'))
  } finally {
    reviewingId.value = null
  }
}

function statusText(s) {
  return { pending: '待审核', running: '抓取中', done: '已完成', failed: '失败', approved: '已通过', rejected: '已拒绝' }[s] || s
}

// 审核队列里区分「纠错已有 POI」与「申请新增 POI」两类来源
function targetText(t) {
  return { bank: '纠错', community: '纠错', new_bank: '新增银行', new_community: '新增小区' }[t] || t
}

function sourceText(s) {
  return { amap: '高德抓取', user_correction: '用户纠错', estimated: '测算补全', manual: '手工录入' }[s] || s
}

function categoryText(c) {
  return { bank: '银行', community: '小区', new_bank: '新增银行', new_community: '新增小区' }[c] || c || '—'
}

// 后端返回带 Z 的 UTC 时间，这里转成浏览器本地时区再显示，
// 避免管理端时间比实际慢 8 小时（此前直接截字符串，等于显示 UTC）。
function fmtTime(iso) {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return String(iso).slice(5, 16)
  const p = (n) => String(n).padStart(2, '0')
  return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}
</script>

<style scoped>
.admin-view { display: flex; flex-direction: column; gap: 16px; overflow-y: auto; min-width: 0; }
.panel {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 18px;
  box-shadow: var(--shadow-1);
  max-width: 100%;
}
/* 面板标题：左侧信号条，统一四个功能区的标题语言 */
.panel h4 {
  position: relative;
  font-size: 14px;
  letter-spacing: 0.02em;
  margin-bottom: 14px;
  padding-left: 10px;
}
.panel h4::before {
  content: "";
  position: absolute;
  left: 0;
  top: 2px;
  bottom: 2px;
  width: 2px;
  border-radius: 2px;
  background: var(--brand);
  box-shadow: 0 0 8px rgba(61, 214, 245, 0.5);
}
.crawl-controls { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
.new-controls { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
.new-controls .inp { flex: 1; min-width: 220px; }
.inp.full { width: 100%; margin-top: 10px; box-sizing: border-box; }
.inp {
  padding: 8px 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  font-size: 13px;
  background: var(--surface-muted);
  color: var(--t1);
  min-width: 0;
  transition: border-color 0.16s ease, box-shadow 0.16s ease;
}
.inp:focus {
  border-color: var(--brand);
  box-shadow: 0 0 0 3px rgba(61, 214, 245, 0.12);
}
.hint { font-size: 12px; color: var(--t3); margin-top: 10px; }

/* 抓取进度 */
.progress-bar {
  margin-top: 12px;
  padding: 9px 12px;
  background: var(--brand-50);
  color: var(--brand);
  border-radius: var(--radius-sm);
  font-size: 12.5px;
  display: flex;
  align-items: center;
  gap: 8px;
  word-break: break-word;
}
.spinner {
  width: 12px;
  height: 12px;
  border-radius: 50%;
  border: 2px solid var(--brand-100);
  border-top-color: var(--brand);
  animation: spin 0.8s linear infinite;
  flex-shrink: 0;
}
@keyframes spin { to { transform: rotate(360deg); } }

.task-list { margin-top: 14px; display: flex; flex-direction: column; gap: 8px; }
.task-row {
  display: flex; align-items: center; gap: 12px;
  padding: 9px 12px; background: var(--surface-muted); border: 1px solid var(--border); border-radius: var(--radius-sm);
  font-size: 12.5px; flex-wrap: wrap;
}
.t-cat { font-weight: 600; }
.t-status { padding: 2px 8px; border-radius: 4px; font-size: 11px; }
.t-status.done { background: rgba(52, 211, 153, 0.12); color: var(--success); }
.t-status.running { background: var(--brand-50); color: var(--brand); }
.t-status.failed { background: rgba(248, 113, 113, 0.12); color: var(--danger); }
.t-status.pending { background: var(--accent-50); color: var(--warning); }
.t-count { color: var(--t2); font-family: var(--mono); font-variant-numeric: tabular-nums; }
.t-time { margin-left: auto; color: var(--t3); font-family: var(--mono); font-variant-numeric: tabular-nums; }

/* 下拉选择框 */
.inp.sel { min-width: 120px; cursor: pointer; }

/* 数据版本记录 */
.version-list { display: flex; flex-direction: column; gap: 8px; }
.version-row {
  display: flex; align-items: center; gap: 12px;
  padding: 9px 12px; background: var(--surface-muted); border: 1px solid var(--border); border-radius: var(--radius-sm);
  font-size: 12.5px; flex-wrap: wrap;
}
.v-src {
  padding: 2px 8px; border-radius: 4px; font-size: 11px;
  background: var(--brand-50); color: var(--brand);
}
.v-src.user_correction { background: var(--accent-50); color: var(--warning); }
.v-src.estimated { background: var(--surface-2); color: var(--t3); }
.v-cat { font-weight: 600; }
.v-count { color: var(--t2); font-family: var(--mono); font-variant-numeric: tabular-nums; }
.v-time { margin-left: auto; color: var(--t3); font-family: var(--mono); font-variant-numeric: tabular-nums; }

/* 加载 / 错误 / 空状态 */
.state-line { margin-top: 12px; font-size: 12.5px; color: var(--t3); word-break: break-word; }
.state-line.err { color: var(--danger); display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
.state-line.empty { text-align: center; padding: 18px; }
.btn:disabled { opacity: 0.55; cursor: not-allowed; }

.correction-list { display: flex; flex-direction: column; gap: 10px; }
.correction-item {
  padding: 12px; border: 1px solid var(--border); border-radius: var(--radius-sm);
  background: var(--surface-muted);
  transition: border-color 0.16s ease;
}
.correction-item:hover { border-color: var(--border-strong); }
.corr-main { display: flex; align-items: center; gap: 10px; font-size: 13px; flex-wrap: wrap; }
.corr-name { font-weight: 600; word-break: break-word; min-width: 0; }
.corr-field { color: var(--t3); font-size: 12px; }
.corr-new { color: var(--brand); word-break: break-word; }
.corr-note { font-size: 12px; color: var(--t3); margin-top: 6px; word-break: break-word; }

/* AI 审核建议：浅色提示块 */
.ai-suggestion {
  margin-top: 8px;
  padding: 8px 10px;
  background: var(--brand-50);
  border: 1px solid var(--brand-100);
  border-radius: var(--radius-sm);
  font-size: 12.5px;
  color: var(--t2);
  display: flex;
  align-items: flex-start;
  gap: 8px;
}
.ai-label { flex-shrink: 0; color: var(--brand); font-weight: 600; }
.ai-text { word-break: break-word; white-space: pre-wrap; }

.corr-actions { display: flex; gap: 8px; margin-top: 10px; align-items: center; flex-wrap: wrap; }
.btn.ok { background: var(--success); color: #04160f; font-weight: 600; }
.btn.reject { background: var(--danger); color: #2a0606; font-weight: 600; }
.btn.ok:disabled, .btn.reject:disabled { opacity: 0.55; cursor: not-allowed; }
.corr-status { font-size: 12px; }
.corr-status.approved { color: var(--success); }
.corr-status.rejected { color: var(--danger); }
.corr-status-text { font-size: 12px; color: var(--t3); }

/* 操作反馈条 */
.toast {
  position: fixed;
  top: 18px;
  left: 50%;
  transform: translateX(-50%);
  z-index: 200;
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 10px 14px;
  border-radius: var(--radius-sm);
  box-shadow: var(--shadow-2);
  font-size: 13px;
  background: var(--glass);
  backdrop-filter: blur(16px);
  -webkit-backdrop-filter: blur(16px);
  border: 1px solid var(--border);
  max-width: calc(100vw - 32px);
  word-break: break-word;
}
.toast.success { border-color: var(--success); color: var(--success); }
.toast.error { border-color: var(--danger); color: var(--danger); }
.toast.info { border-color: var(--brand); color: var(--brand); }
.toast-close { background: none; font-size: 16px; color: var(--t3); line-height: 1; flex-shrink: 0; }

@media (max-width: 768px) {
  .panel { padding: 14px; }
  .t-time { margin-left: 0; }
  .toast { max-width: calc(100vw - 32px); }
}
</style>
