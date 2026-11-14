<template>
  <div class="admin-view">
    <!-- 页面内操作反馈条（替代 alert） -->
    <div v-if="toast" class="toast" :class="toast.type" role="status" data-overlay>
      <span>{{ toast.text }}</span>
      <button class="toast-close" aria-label="关闭提示" @click="toast = null">×</button>
    </div>

    <!-- 管理令牌：仅本次会话（sessionStorage），公网启用 ADMIN_TOKEN 后填写 -->
    <div class="panel">
      <h4>管理令牌（仅本次会话）</h4>
      <div class="token-controls">
        <input
          v-model="adminTokenInput"
          type="password"
          class="inp"
          autocomplete="off"
          placeholder="输入 ADMIN_TOKEN"
          aria-label="管理令牌"
          @keyup.enter="saveAdminToken"
        />
        <button class="btn btn-primary" :disabled="!adminTokenInput.trim()" title="保存到本次会话" @click="saveAdminToken">保存</button>
      </div>
      <p class="hint">公网部署启用 ADMIN_TOKEN 后，在此填写令牌，抓取 / 审核等写操作才会附带 X-Admin-Token 请求头。令牌只保存在本次会话（sessionStorage），不写入 localStorage，关闭标签页即失效。</p>
      <p v-if="tokenSaved" class="hint ok">已保存，当前会话生效。</p>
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
          <!-- seed 徽章：离线种子抓取（fixture）显式标注，不伪装成真实高德抓取 -->
          <span v-if="t.source === 'seed'" class="t-seed" title="离线种子抓取（演示数据 fixture，非高德真实返回）">seed</span>
          <span class="t-count">新增 {{ t.new_count }} / 共 {{ t.total_count }}</span>
          <span class="t-time">{{ fmtTime(t.created_at) }}</span>
          <!-- 失败原因可观测：小字展示，完整内容放 title -->
          <span v-if="t.status === 'failed' && t.error" class="t-error" :title="t.error">{{ t.error }}</span>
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
            <!-- 新增 POI：直接写「新增申请：名称」；已有纠错：字段名 + 旧值 → 新值 -->
            <template v-if="isNewPoi(c.target_type)">
              <span class="corr-name">新增申请：{{ c.poi_name || c.new_value || '（新POI）' }}</span>
              <span class="corr-field">{{ targetText(c.target_type) }}</span>
            </template>
            <template v-else>
              <span class="corr-name">{{ c.poi_name || '（新POI）' }}</span>
              <span class="corr-field">{{ targetText(c.target_type) }}</span>
              <span class="corr-field">{{ fieldText(c.field) }}</span>
              <span class="corr-old">{{ c.old_value || '（空）' }}</span>
              <span class="corr-arrow">→</span>
              <span class="corr-new">{{ c.new_value }}</span>
            </template>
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
      <div v-else-if="verError" class="state-line err" role="alert">
        <span>{{ verError }}</span>
        <button class="btn btn-ghost" title="重新加载版本记录" @click="loadVersions">重试</button>
      </div>
      <p v-else-if="!versions.length" class="state-line empty">暂无版本记录</p>
    </div>
  </div>
</template>

<script setup>
import { ref, onMounted, onBeforeUnmount } from 'vue'
import { describeError } from '../utils/apiError.js'
import { triggerCrawl, listCrawlTasks, fetchCorrections, reviewCorrection, submitCorrection, fetchDataVersions, setAdminToken, getAdminToken } from '../api/poi.js'

const crawlCategory = ref('bank')
const crawling = ref(false)
const polling = ref(false)
const crawlProgress = ref('')
const activeTaskId = ref(null) // 本次手动触发的任务 id，来自 /poi/crawl 响应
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
const verError = ref('')

// 管理令牌（仅本次会话）：sessionStorage，不写入 localStorage 的新键
const adminTokenInput = ref(getAdminToken() || '')
const tokenSaved = ref(!!getAdminToken())

const POLL_INTERVAL = 3000 // 轮询间隔 3s
const POLL_MAX = 8 // 最多轮询 8 次
let pollTimer = null
let pollCount = 0
let pollGeneration = 0 // 每轮轮询的自增代号，卸载 / 重启时让旧回调失效
let destroyed = false // 组件是否已卸载
let toastTimer = null

onMounted(() => {
  loadTasks()
  loadCorrections()
  loadVersions()
})

onBeforeUnmount(() => {
  // 标记销毁并递增代号：避免卸载后定时器 / 在途 await 把轮询「复活」
  destroyed = true
  pollGeneration++
  stopPolling()
  // 组件卸载时清理定时器，避免内存泄漏
  if (toastTimer) clearTimeout(toastTimer)
})

function showToast(typeText, text) {
  toast.value = { type: typeText, text }
  if (toastTimer) clearTimeout(toastTimer)
  toastTimer = setTimeout(() => { toast.value = null }, 4000)
}

// 三态鉴权下的错误翻译：直接把 axios 的英文消息贴给用户，管理端看不懂
// 也不知道去哪补令牌；401/503 明确指向「管理令牌」这一处可操作的位置。
function adminErrText(e, prefix) {
  const st = e?.response?.status
  if (st === 401) return `${prefix}：管理令牌无效，请在下方「管理令牌」输入正确的值`
  if (st === 503) return `${prefix}：服务端未配置审核令牌（ADMIN_TOKEN），管理接口已按 fail-closed 禁用`
  return `${prefix}：${describeError(e)}`
}

async function loadTasks() {
  tasksLoading.value = true
  tasksError.value = ''
  try {
    const res = await listCrawlTasks()
    tasks.value = res.items || []
  } catch (e) {
    tasksError.value = adminErrText(e, '任务列表加载失败')
  } finally {
    tasksLoading.value = false
  }
}

async function loadCorrections() {
  corrLoading.value = true
  corrError.value = ''
  try {
    // 只取待审项，避免旧已审记录挤掉待审项（审核队列里非待审无需显示）
    const res = await fetchCorrections('pending')
    corrections.value = res.items || []
  } catch (e) {
    corrError.value = adminErrText(e, '审核队列加载失败')
  } finally {
    corrLoading.value = false
  }
}

async function doCrawl() {
  if (crawling.value || polling.value) return
  crawling.value = true
  crawlProgress.value = ''
  try {
    const res = await triggerCrawl({ category: crawlCategory.value })
    // 后端返回 { task_id, status }：记住本次任务，轮询按 id 精确查找，不取列表第一项
    activeTaskId.value = res?.task_id ?? res?.id ?? null
    showToast('success', '抓取任务已启动，正在跟踪进度')
    await loadTasks() // 立即拉一次，拿到最新任务
    startPolling() // 启动轻量轮询跟踪进度
  } catch (e) {
    showToast('error', '抓取启动失败：' + describeError(e, '请稍后重试'))
  } finally {
    crawling.value = false
  }
}

// 启动轮询：每 3s 拉一次任务列表，最多 8 次或本次任务不再 running
function startPolling() {
  stopPolling()
  pollGeneration++ // 新的一轮：让上一轮在途回调立即失效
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

// 卸载 / 重启轮询后，旧代号或已销毁的回调一律不再继续
function pollStale(gen) {
  return destroyed || gen !== pollGeneration
}

async function pollOnce() {
  const gen = pollGeneration
  if (pollStale(gen)) return // await 前校验
  try {
    const res = await listCrawlTasks()
    if (pollStale(gen)) return // await 后校验
    tasks.value = res.items || []
    // 按本次触发的任务 id 精确查找，不取列表第一项（列表里还有历史任务）
    const active = tasks.value.find((t) => t.id === activeTaskId.value)
    const status = active?.status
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
    if (pollStale(gen)) return // 再次 setTimeout 前校验
    pollTimer = setTimeout(pollOnce, POLL_INTERVAL)
  } catch (e) {
    if (pollStale(gen)) return
    finishPolling('', false, '任务状态同步失败：' + describeError(e))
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
  verError.value = ''
  try {
    const res = await fetchDataVersions(20)
    versions.value = res.items || []
  } catch (e) {
    // 失败与「暂无版本记录」区分开，不要把失败伪装成空数据
    verError.value = adminErrText(e, '版本记录加载失败')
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
    showToast('error', '提交失败：' + describeError(e, '请稍后重试'))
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
    // 后端 401 / 校验失败会在 detail 里给出可读原因，优先展示
    showToast('error', '审核操作失败：' + describeError(e, '请稍后重试'))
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

// 是否为「申请新增 POI」类（而非对已有 POI 的纠错）
function isNewPoi(t) {
  return t === 'new_bank' || t === 'new_community'
}

// 纠错字段中文名，便于审核队列展示「字段名 + 旧值 → 新值」
function fieldText(f) {
  return {
    name: '名称', address: '地址', phone: '电话',
    business_hours: '营业时间', avg_price: '均价',
    built_year: '建成年代', property_fee: '物业费',
  }[f] || f || '字段'
}

// 管理令牌保存到 sessionStorage（仅本次会话），不写 localStorage 的新键
function saveAdminToken() {
  const t = adminTokenInput.value.trim()
  setAdminToken(t)
  tokenSaved.value = !!t
  showToast(t ? 'success' : 'info', t ? '管理令牌已保存到本次会话' : '已清除管理令牌')
  // 立刻按新令牌重拉三个管理端只读接口：
  // 抓取任务 / 纠错队列 / 版本留痕现在都要 X-Admin-Token，若只保存不重载，
  // 用户填完令牌看到的仍是上次 401 留下的「加载失败」，会以为令牌无效。
  loadTasks()
  loadCorrections()
  loadVersions()
}

function sourceText(s) {
  return { amap: '高德抓取', user_correction: '用户纠错', estimated: '公开数据校准', manual: '手工录入' }[s] || s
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
  background: var(--surface-grad, var(--surface));
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 18px;
  box-shadow: var(--shadow-1);
  max-width: 100%;
  transition: box-shadow 0.18s ease;
}
.panel:hover { box-shadow: var(--shadow-2); }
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
  width: 3px;
  border-radius: 2px;
  background: var(--brand-grad, var(--brand));
  box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.08);
}
.crawl-controls { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
.new-controls { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
.new-controls .inp { flex: 1; min-width: 220px; }
.token-controls { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
.token-controls .inp { flex: 1; min-width: 220px; }
.inp.full { width: 100%; margin-top: 10px; box-sizing: border-box; }
.inp {
  padding: 8px 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  font-size: 13px;
  background: var(--surface);
  box-shadow: inset 0 1px 2px rgba(15, 23, 42, 0.04);
  color: var(--t1);
  min-width: 0;
  transition: border-color 0.16s ease, box-shadow 0.16s ease;
}
.inp:focus {
  border-color: var(--brand);
  box-shadow: var(--ring, 0 0 0 3px rgba(37, 99, 235, 0.12));
}
.hint { font-size: 12px; color: var(--t3); margin-top: 10px; }
.hint.ok { color: var(--success); }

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
  padding: 10px 12px; background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius-sm);
  font-size: 12.5px; flex-wrap: wrap;
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.6);
  transition: border-color 0.16s ease, box-shadow 0.16s ease;
}
.task-row:hover { border-color: var(--border-strong); box-shadow: var(--shadow-1); }
.t-cat { font-weight: 600; }
.t-status { padding: 2px 9px; border-radius: 999px; font-size: 11px; }
.t-status.done { background: rgba(22, 163, 74, 0.12); color: var(--success); }
.t-status.running { background: var(--brand-50); color: var(--brand); }
.t-status.failed { background: rgba(220, 38, 38, 0.12); color: var(--danger); }
.t-status.pending { background: var(--accent-50); color: var(--warning); }
.t-seed { padding: 2px 9px; border-radius: 999px; font-size: 11px; font-family: var(--mono); background: rgba(124, 58, 237, 0.12); color: #7c3aed; }
.t-count { color: var(--t2); font-family: var(--mono); font-variant-numeric: tabular-nums; }
.t-time { margin-left: auto; color: var(--t3); font-family: var(--mono); font-variant-numeric: tabular-nums; }
.t-error { flex-basis: 100%; font-size: 11.5px; color: var(--danger); word-break: break-word; }

/* 下拉选择框 */
.inp.sel { min-width: 120px; cursor: pointer; }

/* 数据版本记录 */
.version-list { display: flex; flex-direction: column; gap: 8px; }
.version-row {
  display: flex; align-items: center; gap: 12px;
  padding: 10px 12px; background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius-sm);
  font-size: 12.5px; flex-wrap: wrap;
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.6);
  transition: border-color 0.16s ease, box-shadow 0.16s ease;
}
.version-row:hover { border-color: var(--border-strong); box-shadow: var(--shadow-1); }
.v-src {
  padding: 2px 9px; border-radius: 999px; font-size: 11px;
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
  background: var(--surface);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.6);
  transition: border-color 0.16s ease, box-shadow 0.16s ease;
}
.correction-item:hover { box-shadow: var(--shadow-1); }
.correction-item:hover { border-color: var(--border-strong); }
.corr-main { display: flex; align-items: center; gap: 10px; font-size: 13px; flex-wrap: wrap; }
.corr-name { font-weight: 600; word-break: break-word; min-width: 0; }
.corr-field { color: var(--t3); font-size: 12px; }
.corr-new { color: var(--brand); word-break: break-word; }
.corr-old { color: var(--t3); font-size: 12px; word-break: break-word; }
.corr-arrow { color: var(--t3); font-size: 12px; }
.corr-note { font-size: 12px; color: var(--t3); margin-top: 6px; word-break: break-word; }

/* AI 审核建议：浅色提示块 */
.ai-suggestion {
  margin-top: 8px;
  padding: 9px 11px;
  background: linear-gradient(180deg, var(--brand-50), rgba(255, 255, 255, 0.9));
  border: 1px solid var(--brand-100);
  /* 左侧品蓝竖线：与面板标题信号条同一套语言，区分「建议」与正文 */
  border-left: 3px solid var(--brand);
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
.btn.ok { background: var(--success); color: #f0fdf4; font-weight: 600; }
.btn.reject { background: var(--danger); color: #fef2f2; font-weight: 600; }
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
  backdrop-filter: blur(10px) saturate(120%);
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
